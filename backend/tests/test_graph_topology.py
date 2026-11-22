"""图拓扑回归：防止"多入边节点被触发多次"这个 bug 复活。

背景：compose 有三个上游（天气/酒店/retrieve），其中 retrieve 串在 search_pois 后面，
比另外两路晚一个 super-step。如果把上游分别连三条边，compose 会被触发两次
（模型调用翻倍、成本翻倍），而且第一次拿不到 references。

这个测试不依赖 fastembed：用假 retriever 即可，只验证拓扑。
"""

import asyncio
from pathlib import Path

from app.agent.fixture_toolbox import FixtureToolbox
from app.agent.graph import build_graph, initial_state
from app.agent.tools import MockComposer
from app.models.schemas import TripRequest

FIXTURE = Path(__file__).resolve().parents[1] / "spikes" / "fixtures" / "beijing.json"

REQUEST = TripRequest(
    city="北京", start_date="2026-11-21", end_date="2026-11-23", travel_days=3,
    transportation="公共交通", accommodation="经济型酒店",
    preferences=["历史文化"], free_text_input="",
)


class FakeRetriever:
    """只验证拓扑，不需要真模型。"""

    def search(self, queries, city=None, **kwargs):
        return []


def _run():
    graph = build_graph(FixtureToolbox(FIXTURE), MockComposer(), FakeRetriever())
    return asyncio.run(graph.ainvoke(initial_state(REQUEST), config={"recursion_limit": 20}))


def test_compose_runs_exactly_once():
    result = _run()
    compose_calls = [t for t in result.get("trace", []) if t["tool"] == "compose"]
    assert len(compose_calls) == 1, f"compose 被触发 {len(compose_calls)} 次，说明 join 没生效"


def test_validate_runs_exactly_once_on_happy_path():
    result = _run()
    validate_calls = [t for t in result.get("trace", []) if t["tool"] == "validate"]
    assert len(validate_calls) == 1


def test_retrieve_runs_after_search_pois():
    result = _run()
    tools = [t["tool"] for t in result.get("trace", [])]
    assert "rag.retrieve" in tools
    assert tools.index("amap.search_pois") < tools.index("rag.retrieve") < tools.index("compose")


def test_status_ok_with_fixture():
    assert _run().get("status") == "ok"
