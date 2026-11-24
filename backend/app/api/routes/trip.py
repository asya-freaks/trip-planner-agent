"""旅行规划 API（A5 切图 / 阶段3 Trace + SSE）。

端点：
  POST /api/trip/plan           一次性返回（保底 / 灰度对比）
  POST /api/trip/plan/stream    SSE 推事件（新业务）
  GET  /api/trip/health
  GET  /api/trip/trace/{id}     查询一次请求的 span 树
"""

import asyncio
import json
import re
import time
import uuid
from contextlib import suppress

from fastapi import APIRouter, HTTPException, Request, Response
from sse_starlette.sse import EventSourceResponse

from ...agent.graph import initial_state
from ...agent.guards import BudgetExceeded, reset_budget, start_budget
from ...agent.runtime import get_runtime
from ...agent.trace import TRACE_DIR, flush_trace, reset_trace, start_trace
from ...models.schemas import TripPlanResponse, TripRequest

router = APIRouter(prefix="/trip", tags=["旅行规划"])

TRACE_ID_RE = re.compile(r"^[0-9a-f]{8}$")


@router.post("/plan", response_model=TripPlanResponse, summary="生成旅行计划")
async def plan_trip(request: TripRequest, response: Response):
    runtime = get_runtime()
    trace_id = uuid.uuid4().hex[:8]

    start_trace(trace_id)
    start_budget()
    try:
        graph = await runtime.graph()
        result = await graph.ainvoke(
            initial_state(request, trace_id), config={"recursion_limit": 20}
        )
    except BudgetExceeded as exc:
        response.headers["X-Trace-Id"] = trace_id
        raise HTTPException(
            status_code=504,
            detail={"message": "请求预算耗尽，已中止", "error": str(exc), "trace_id": trace_id},
        ) from exc
    except Exception as exc:
        response.headers["X-Trace-Id"] = trace_id
        raise HTTPException(
            status_code=503,
            detail={
                "message": f"旅行规划服务不可用：{type(exc).__name__}",
                "error": str(exc)[:300],
                "trace_id": trace_id,
            },
        ) from exc
    finally:
        flush_trace()
        reset_trace()
        reset_budget()

    response.headers["X-Trace-Id"] = trace_id
    draft = result.get("draft")
    if draft is None:
        raise HTTPException(
            status_code=502,
            detail={
                "message": "生成失败，未产出可用的行程",
                "errors": (result.get("errors") or [])[:5],
                "trace_id": trace_id,
            },
        )

    message = (
        "旅行计划生成成功"
        if result.get("status") == "ok"
        else "部分信息缺失，已降级返回（详见 errors）"
    )
    return TripPlanResponse(success=True, message=message, data=draft)


@router.post("/plan/stream", summary="生成旅行计划（SSE 流式）")
async def plan_trip_stream(payload: TripRequest, _: Request):
    """事件类型：span_start / span_end / final / error。

    实现在意两件事：
      1. 图在独立 task 里跑，SSE 生成器只负责消费队列（互不阻塞）
      2. 客户端断开 → 取消 task + flush trace + 重置 ContextVar
    """

    runtime = get_runtime()
    trace_id = uuid.uuid4().hex[:8]
    queue: asyncio.Queue[dict] = asyncio.Queue()

    def emit(event: dict) -> None:
        queue.put_nowait(event)

    start_trace(trace_id, on_event=emit)
    start_budget()

    async def run_graph() -> None:
        started = time.perf_counter()
        try:
            graph = await runtime.graph()
            result = await graph.ainvoke(
                initial_state(payload, trace_id), config={"recursion_limit": 20}
            )
            draft = result.get("draft")
            emit(
                {
                    "type": "final",
                    "trace_id": trace_id,
                    "status": result.get("status"),
                    "ms": int((time.perf_counter() - started) * 1000),
                    "tokens": result.get("token_usage") or {},
                    "errors": (result.get("errors") or [])[:5],
                    "warnings": (result.get("warnings") or [])[:5],
                    "plan": draft.model_dump(mode="json") if draft else None,
                }
            )
        except BudgetExceeded as exc:
            emit({"type": "error", "trace_id": trace_id, "kind": "budget", "message": str(exc)})
        except Exception as exc:
            emit(
                {
                    "type": "error",
                    "trace_id": trace_id,
                    "kind": "internal",
                    "message": f"{type(exc).__name__}: {exc}",
                }
            )

    task = asyncio.create_task(run_graph())

    async def event_stream():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=20)
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "{}"}
                    continue
                yield {"event": event["type"], "data": json.dumps(event, ensure_ascii=False)}
                if event["type"] in ("final", "error"):
                    break
        finally:
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
            flush_trace()
            reset_trace()
            reset_budget()

    return EventSourceResponse(
        event_stream(), ping=15, headers={"X-Trace-Id": trace_id, "Cache-Control": "no-cache"}
    )


@router.get("/trace/{trace_id}", summary="查询一次请求的 span 树")
async def get_trace(trace_id: str):
    if not TRACE_ID_RE.match(trace_id):
        raise HTTPException(status_code=400, detail="trace_id 格式非法")
    path = TRACE_DIR / f"{trace_id}.jsonl"
    if not path.exists():
        raise HTTPException(status_code=404, detail="trace 不存在")

    spans = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    # 墙钟总时长 = 最晚结束 - 最早开始（不是 max(ms)，并行 span 会重叠）
    if spans:
        starts = [span["started_at"] for span in spans]
        ends = [span["started_at"] + span.get("ms", 0) / 1000 for span in spans]
        total_ms = int((max(ends) - min(starts)) * 1000)
    else:
        total_ms = 0

    return {
        "trace_id": trace_id,
        "span_count": len(spans),
        "total_ms": total_ms,
        "spans": spans,
    }


@router.get("/health", summary="健康检查")
async def health_check():
    runtime = get_runtime()
    return {
        "status": "healthy",
        "service": "trip-planner",
        "backend": runtime.mode,
        "initialized": runtime.initialized,
    }
