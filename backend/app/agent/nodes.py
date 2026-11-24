"""阶段 1 / A3：节点。每个节点只做一件事，失败一律翻译成状态。

约定：
  * 节点返回 dict，只包含"我改了的字段"；框架负责 merge。
  * 有 IO 的节点自己 try/except，把异常写进 errors 和 trace，绝不向上抛。
  * 纯规则调用 rules.py，节点本身只负责计时和装配。

A6（RAG）新增：
  * retrieve 节点：依赖 search_pois 的候选景点名（实测证明"具体 query"才召得回）
  * compose/repair 把 references 一起传给生成器
"""

import time
import uuid

from ..models.schemas import TripPlan, TripRequest
from .guards import add_tokens
from .rules import (
    audit_citations,
    audit_closure_conflicts,
    audit_grounding,
    mechanical_repair,
    validate_plan,
)
from .state import ToolTrace, TripState
from .trace import current_tracer


def _account_usage(usage: dict[str, int]) -> None:
    """把 token 记进预算闸，同时挂到当前 span 上（Trace 要能按 span 汇总）。"""

    add_tokens(usage)
    tracer = current_tracer()
    span = tracer.current_span() if tracer else None
    if span is not None:
        span["attrs"]["tokens"] = usage


def _trace(tool: str, ok: bool, started: float, error: str | None = None) -> ToolTrace:
    return {"tool": tool, "ok": ok, "ms": int((time.perf_counter() - started) * 1000), "error": error}


def route_after_validate(state: TripState) -> str:
    """条件边的路由器：纯函数，只读 state，不做 IO。"""

    if not state.get("validation_errors"):
        return "ok"
    if state.get("repair_attempts", 0) < 1:
        return "repair"
    return "degraded"


def build_rag_queries(request: TripRequest, attractions) -> list[str]:
    """用"景点名 + 意图"构造 query。

    实测（spikes/22、23）：泛化 query（"北京 预约 开放时间"）全部低于阈值，
    而"故宫博物院 预约 开放时间"能到 0.756。向量检索要求 query 和 chunk 一样具体。
    """

    queries = [f"{poi.name} 预约 开放时间" for poi in attractions[:4]]
    if request.free_text_input:
        queries.append(f"{request.city} {request.free_text_input}")
    queries.append(f"{request.city} 旅行注意事项")
    return queries


class Nodes:
    """把所有节点绑在一个对象上，依赖（工具、生成器、检索器）从构造函数注入。"""

    def __init__(self, toolbox, composer, retriever=None) -> None:
        self.toolbox = toolbox
        self.composer = composer
        self.retriever = retriever

    # ---------- 入口 ----------
    async def intake(self, state: TripState) -> dict:
        started = time.perf_counter()
        request: TripRequest = state["request"]
        notes: list[str] = []

        start = _parse_date(request.start_date)
        end = _parse_date(request.end_date)
        updates: dict = {}
        if start > end:
            start, end = end, start
            updates.update(start_date=start.isoformat(), end_date=end.isoformat())
            notes.append("起止日期颠倒，已自动交换")

        actual_days = (end - start).days + 1
        if actual_days != request.travel_days:
            updates["travel_days"] = actual_days
            notes.append(f"travel_days={request.travel_days} 与日期跨度 {actual_days} 不一致，已按日期修正")

        if updates:
            request = request.model_copy(update=updates)

        return {
            "request": request,
            "trace_id": state.get("trace_id") or uuid.uuid4().hex[:8],
            "status": "running",
            "repair_attempts": 0,
            "trace": [_trace("intake", True, started)],
            "errors": notes,
        }

    # ---------- 三路并行 ----------
    async def search_pois(self, state: TripState) -> dict:
        started = time.perf_counter()
        try:
            pois = await self.toolbox.search_pois(state["request"])
            return {"attractions": pois, "trace": [_trace("amap.search_pois", True, started)]}
        except Exception as exc:
            return {
                "attractions": [],
                "trace": [_trace("amap.search_pois", False, started, str(exc))],
                "errors": [f"景点搜索失败：{exc}"],
            }

    async def fetch_weather(self, state: TripState) -> dict:
        started = time.perf_counter()
        try:
            weather = await self.toolbox.fetch_weather(state["request"])
            return {"weather": weather, "trace": [_trace("amap.fetch_weather", True, started)]}
        except Exception as exc:
            return {
                "weather": [],
                "trace": [_trace("amap.fetch_weather", False, started, str(exc))],
                "errors": [f"天气查询失败：{exc}"],
            }

    async def search_hotels(self, state: TripState) -> dict:
        started = time.perf_counter()
        try:
            hotels = await self.toolbox.search_hotels(state["request"])
            return {"hotels": hotels, "trace": [_trace("amap.search_hotels", True, started)]}
        except Exception as exc:
            return {
                "hotels": [],
                "trace": [_trace("amap.search_hotels", False, started, str(exc))],
                "errors": [f"酒店搜索失败：{exc}"],
            }

    # ---------- 检索（依赖景点候选）----------
    async def retrieve(self, state: TripState) -> dict:
        started = time.perf_counter()

        if self.retriever is None:
            return {
                "references": [],
                "retrieval_miss": True,
                "trace": [_trace("rag.retrieve", True, started)],
            }

        try:
            request = state["request"]
            queries = build_rag_queries(request, state.get("attractions", []))
            docs = self.retriever.search(queries, city=request.city)
            references = [
                {
                    "id": doc.card.id,
                    "title": doc.card.title,
                    "text": doc.card.text,
                    "score": round(doc.score, 3),
                    "source": doc.card.source,
                }
                for doc in docs
            ]
            return {
                "references": references,
                "retrieval_miss": not references,
                "trace": [_trace("rag.retrieve", True, started)],
            }
        except Exception as exc:
            return {
                "references": [],
                "retrieval_miss": True,
                "trace": [_trace("rag.retrieve", False, started, str(exc))],
                "errors": [f"知识检索失败：{exc}"],
            }

    # ---------- 生成 ----------
    async def compose(self, state: TripState) -> dict:
        started = time.perf_counter()
        try:
            draft = await self.composer.compose(
                state["request"],
                state.get("attractions", []),
                state.get("weather", []),
                state.get("hotels", []),
                state.get("validation_errors", []),
                references=state.get("references", []),
            )
            usage = getattr(self.composer, "last_usage", None) or {}
            _account_usage(usage)
            return {
                "draft": draft,
                "token_usage": usage,
                "trace": [_trace("compose", True, started)],
            }
        except Exception as exc:
            return {
                "draft": None,
                "trace": [_trace("compose", False, started, str(exc))],
                "errors": [f"生成失败：{exc}"],
            }

    # ---------- 校验 ----------
    async def validate(self, state: TripState) -> dict:
        started = time.perf_counter()
        draft: TripPlan | None = state.get("draft")
        references = state.get("references", [])
        warnings: list[str] = []

        if draft is None:
            errors = ["没有可校验的草案"]
        else:
            errors = validate_plan(draft, state["request"])
            errors += audit_citations(draft, references)         # 阻断：引用了不存在的资料
            errors += audit_closure_conflicts(draft, references)  # 阻断：周一闭馆的景点排周一
            warnings = audit_grounding(draft, references)         # 告警：具体断言无依据

        return {
            "validation_errors": errors,
            "warnings": warnings,
            "status": "ok" if not errors else "running",
            "trace": [_trace("validate", not errors, started)],
        }

    # ---------- 修复（三级阶梯：机械 → 模型 → 降级）----------
    async def repair(self, state: TripState) -> dict:
        started = time.perf_counter()
        attempts = state.get("repair_attempts", 0) + 1
        request = state["request"]
        draft: TripPlan | None = state.get("draft")
        references = state.get("references", [])
        notes: list[str] = []
        usage: dict[str, int] = {}

        if draft is None:
            try:
                draft = await self.composer.compose(
                    request,
                    state.get("attractions", []),
                    state.get("weather", []),
                    state.get("hotels", []),
                    state.get("validation_errors", []),
                    references=references,
                )
                usage = getattr(self.composer, "last_usage", None) or {}
                _account_usage(usage)
                notes.append("没有草案，已请求模型重新生成")
            except Exception as exc:
                return {
                    "repair_attempts": attempts,
                    "trace": [_trace("repair", False, started, str(exc))],
                    "errors": [f"模型重生成失败：{exc}"],
                }
        else:
            fixed, notes = mechanical_repair(draft)
            remaining = validate_plan(fixed, request)

            if remaining:
                try:
                    fixed = await self.composer.compose(
                        request,
                        state.get("attractions", []),
                        state.get("weather", []),
                        state.get("hotels", []),
                        remaining,
                        references=references,
                        current=fixed,
                    )
                    usage = getattr(self.composer, "last_usage", None) or {}
                    _account_usage(usage)
                    notes.append(
                        f"机械修复后仍有 {len(remaining)} 条问题，已请求模型修正："
                        + "；".join(remaining[:3])
                    )
                except Exception as exc:
                    notes.append(f"模型修复失败，保留机械修复结果：{exc}")
            draft = fixed

        return {
            "draft": draft,
            "repair_attempts": attempts,
            "token_usage": usage,
            "trace": [_trace("repair", True, started)],
            "errors": notes,
        }

    # ---------- 降级出口 ----------
    async def degraded(self, state: TripState) -> dict:
        started = time.perf_counter()
        reasons = "; ".join(state.get("validation_errors", [])) or "未知原因"
        return {
            "status": "degraded",
            "errors": [f"降级返回（保留已完成部分）：{reasons}"],
            "trace": [_trace("degraded", True, started)],
        }


def _parse_date(value: str):
    from datetime import date

    return date.fromisoformat(value)
