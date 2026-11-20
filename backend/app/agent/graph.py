"""阶段 1 / A2：建图。

一张图只有三种边：普通边（无条件）、条件边（读 state 决定去哪）、并行边（一个源多个目标）。
join 不用写：目标节点会等所有入边都完成。
"""

from langgraph.graph import END, START, StateGraph

from ..models.schemas import TripRequest
from .nodes import Nodes, route_after_validate
from .state import TripState

TOOL_NODES = ("search_pois", "fetch_weather", "search_hotels")


def build_graph(toolbox, composer):
    """依赖从外部注入：A2 传 Mock，A3 传真实现，图不变。"""

    nodes = Nodes(toolbox, composer)
    graph = StateGraph(TripState)

    for name in ("intake", *TOOL_NODES, "compose", "validate", "repair", "degraded"):
        graph.add_node(name, getattr(nodes, name))

    graph.add_edge(START, "intake")
    for name in TOOL_NODES:
        graph.add_edge("intake", name)   # fan-out：三路同时出发
        graph.add_edge(name, "compose")  # join：compose 等三路都回来

    graph.add_edge("compose", "validate")
    graph.add_conditional_edges(
        "validate",
        route_after_validate,
        {"ok": END, "repair": "repair", "degraded": "degraded"},
    )
    graph.add_edge("repair", "validate")   # 修完再校验，形成闭环
    graph.add_edge("degraded", END)

    return graph.compile()


def initial_state(request: TripRequest) -> dict:
    """reducer 字段显式给初值，不依赖框架对"首次写入"的默认处理。"""

    return {"request": request, "trace": [], "errors": [], "token_usage": {}}
