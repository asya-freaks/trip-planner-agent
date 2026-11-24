"""阶段 1 / A6：建图。

拓扑（A6 调整：retrieve 依赖景点候选，不再是纯 fan-out）：

    intake ──┬─→ search_pois ──→ retrieve ──┐
             ├─→ fetch_weather ─────────────┤
             └─→ search_hotels ─────────────┴─→ compose → validate → …

为什么 retrieve 要串在 search_pois 后面：
  实测泛化 query 全部低于阈值，只有"景点名 + 意图"才召得回（spikes/22、23）。
  图的边必须反映真实依赖，不能为了"看起来并行"把依赖藏进节点里。
  代价可忽略：retrieve 约 20ms，而 search_pois 是秒级。
"""

from langgraph.graph import END, START, StateGraph

from ..models.schemas import TripRequest
from .guards import GuardedToolbox
from .nodes import Nodes, route_after_validate
from .state import TripState
from .trace import traced_node

# 与 intake 并行的三路外部工具
TOOL_NODES = ("search_pois", "fetch_weather", "search_hotels")


def build_graph(toolbox, composer, retriever=None):
    """依赖从外部注入；工具箱统一套动作闸，节点统一套 span。"""

    nodes = Nodes(GuardedToolbox(toolbox), composer, retriever)
    graph = StateGraph(TripState)

    for name in ("intake", *TOOL_NODES, "retrieve", "compose", "validate", "repair", "degraded"):
        graph.add_node(name, traced_node(name, getattr(nodes, name)))

    graph.add_edge(START, "intake")
    for name in TOOL_NODES:
        graph.add_edge("intake", name)   # fan-out：三路同时出发

    graph.add_edge("search_pois", "retrieve")   # 检索需要景点名

    # 关键：显式等待全部上游，而不是分别连三条边。
    # LangGraph 的多入边节点会在"每个上游到达"时各触发一次：
    # 天气/酒店在第 1 步完成、retrieve 在第 2 步完成，分别连边会让 compose 跑两次。
    graph.add_edge(["fetch_weather", "search_hotels", "retrieve"], "compose")

    graph.add_edge("compose", "validate")
    graph.add_conditional_edges(
        "validate",
        route_after_validate,
        {"ok": END, "repair": "repair", "degraded": "degraded"},
    )
    graph.add_edge("repair", "validate")   # 修完再校验，形成闭环
    graph.add_edge("degraded", END)

    return graph.compile()


def initial_state(request: TripRequest, trace_id: str | None = None) -> dict:
    """reducer 字段显式给初值，不依赖框架对"首次写入"的默认处理。"""

    state = {"request": request, "trace": [], "errors": [], "token_usage": {}}
    if trace_id:
        state["trace_id"] = trace_id
    return state
