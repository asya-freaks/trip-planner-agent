"""阶段 1 / A2：节点。每个节点只做一件事，失败一律翻译成状态。

约定：
  * 节点返回 dict，只包含"我改了的字段"；框架负责 merge。
  * 有 IO 的节点自己 try/except，把异常写进 errors 和 trace，绝不向上抛。
  * 纯规则调用 rules.py，节点本身只负责计时和装配。
"""

import time
import uuid

from ..models.schemas import TripPlan, TripRequest
from .rules import mechanical_repair, validate_plan
from .state import ToolTrace, TripState


def _trace(tool: str, ok: bool, started: float, error: str | None = None) -> ToolTrace:
    return {"tool": tool, "ok": ok, "ms": int((time.perf_counter() - started) * 1000), "error": error}


def route_after_validate(state: TripState) -> str:
    """条件边的路由器：纯函数，只读 state，不做 IO。"""

    if not state.get("validation_errors"):
        return "ok"
    if state.get("repair_attempts", 0) < 1:
        return "repair"
    return "degraded"


class Nodes:
    """把所有节点绑在一个对象上，依赖（工具、生成器）从构造函数注入。

    这样 A3 换成真高德、真模型时，只换注入的对象，节点代码不动。
    """

    def __init__(self, toolbox, composer) -> None:
        self.toolbox = toolbox
        self.composer = composer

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
            "trace_id": uuid.uuid4().hex[:8],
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
            )
            usage = getattr(self.composer, "last_usage", None) or {}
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
        if draft is None:
            errors = ["没有可校验的草案"]
        else:
            errors = validate_plan(draft, state["request"])
        return {
            "validation_errors": errors,
            "status": "ok" if not errors else "running",
            "trace": [_trace("validate", not errors, started)],
        }

    # ---------- 修复（三级阶梯：机械 → 模型 → 降级）----------
    async def repair(self, state: TripState) -> dict:
        started = time.perf_counter()
        attempts = state.get("repair_attempts", 0) + 1
        request = state["request"]
        draft: TripPlan | None = state.get("draft")
        notes: list[str] = []
        usage: dict[str, int] = {}

        if draft is None:
            # 没有草案可修：只能让模型从头来一次
            try:
                draft = await self.composer.compose(
                    request,
                    state.get("attractions", []),
                    state.get("weather", []),
                    state.get("hotels", []),
                    state.get("validation_errors", []),
                )
                usage = getattr(self.composer, "last_usage", None) or {}
                notes.append("没有草案，已请求模型重新生成")
            except Exception as exc:
                return {
                    "repair_attempts": attempts,
                    "trace": [_trace("repair", False, started, str(exc))],
                    "errors": [f"模型重生成失败：{exc}"],
                }
        else:
            # 第 1 级：机械修复（免费、确定）
            fixed, notes = mechanical_repair(draft)
            remaining = validate_plan(fixed, request)

            # 第 2 级：机械修不动的，带错误清单问模型一次
            if remaining:
                try:
                    fixed = await self.composer.compose(
                        request,
                        state.get("attractions", []),
                        state.get("weather", []),
                        state.get("hotels", []),
                        remaining,
                        current=fixed,
                    )
                    usage = getattr(self.composer, "last_usage", None) or {}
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
