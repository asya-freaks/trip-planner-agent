"""旅行规划 API（A5 切图 / 阶段3 接入 Trace 与预算闸）。

对外契约不变：
  POST /api/trip/plan  -> TripPlanResponse{success, message, data}
  GET  /api/trip/health

阶段 3 新增：
  * 每个请求生成 trace_id，写 X-Trace-Id 响应头
  * 请求级预算（90s / 30k token / 20 次工具），超限返回 504
  * trace 落盘到 backend/.cache/traces/<trace_id>.jsonl
"""

import uuid

from fastapi import APIRouter, HTTPException, Response

from ...agent.graph import initial_state
from ...agent.guards import BudgetExceeded, reset_budget, start_budget
from ...agent.runtime import get_runtime
from ...agent.trace import flush_trace, reset_trace, start_trace
from ...models.schemas import TripPlanResponse, TripRequest

router = APIRouter(prefix="/trip", tags=["旅行规划"])


@router.post(
    "/plan",
    response_model=TripPlanResponse,
    summary="生成旅行计划",
    description="根据用户输入的旅行需求,生成详细的旅行计划",
)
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


@router.get("/health", summary="健康检查", description="检查旅行规划服务是否正常")
async def health_check():
    runtime = get_runtime()
    return {
        "status": "healthy",
        "service": "trip-planner",
        "backend": runtime.mode,
        "initialized": runtime.initialized,
    }
