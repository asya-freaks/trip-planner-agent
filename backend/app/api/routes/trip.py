"""旅行规划 API（A5：内部换成 LangGraph 图，对外契约不变）。

对外仍然只暴露：
  POST /api/trip/plan  -> TripPlanResponse{success, message, data: TripPlan}
  GET  /api/trip/health

新增的只有一个响应头 X-Trace-Id（不改 JSON 结构），方便排查一次请求走了哪些节点。
"""

from fastapi import APIRouter, HTTPException, Response

from ...agent.graph import initial_state
from ...agent.runtime import get_runtime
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

    try:
        graph = await runtime.graph()
        result = await graph.ainvoke(initial_state(request), config={"recursion_limit": 20})
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"旅行规划服务不可用：{type(exc).__name__}: {exc}",
        ) from exc

    trace_id = result.get("trace_id") or ""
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
