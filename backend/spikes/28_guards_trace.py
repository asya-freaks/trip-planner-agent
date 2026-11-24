"""阶段 3 演示：Trace 落盘 + 三道闸（深度/动作/成本）。

  Part 1  正常请求 → span 树 + JSONL
  Part 2  深度闸：A→B→A 的环，recursion_limit=3 应抛 GraphRecursionError
  Part 3  动作闸：同一工具同参数第 2 次调用被拒
  Part 4  成本闸：deadline 到期

运行：cd backend && HF_HUB_OFFLINE=1 .venv\\Scripts\\python.exe spikes\\28_guards_trace.py
"""

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.fixture_toolbox import FixtureToolbox
from app.agent.graph import build_graph, initial_state
from app.agent.guards import (
    BudgetExceeded,
    GuardedToolbox,
    ToolCallRejected,
    check_deadline,
    reset_budget,
    start_budget,
)
from app.agent.tools import MockComposer, MockToolbox
from app.agent.trace import flush_trace, reset_trace, start_trace
from app.models.schemas import TripRequest

ROOT = Path(__file__).resolve().parents[1]
REQUEST = TripRequest(
    city="北京", start_date="2026-11-21", end_date="2026-11-23", travel_days=3,
    transportation="公共交通", accommodation="经济型酒店",
    preferences=["历史文化"], free_text_input="",
)


class FakeRetriever:
    def search(self, queries, city=None, **kwargs):
        return []


async def part1_trace() -> None:
    print("=" * 68)
    print("Part 1 正常请求：span 树 + JSONL")
    print("=" * 68)
    start_trace("demo-trace-01")
    start_budget()
    trace_file = ROOT / ".cache" / "traces" / "demo-trace-01.jsonl"
    trace_file.unlink(missing_ok=True)          # 避免读到上一次追加的旧 span
    graph = build_graph(FixtureToolbox(ROOT / "spikes" / "fixtures" / "beijing.json"),
                        MockComposer(), FakeRetriever())
    tracer = __import__("app.agent.trace", fromlist=["current_tracer"]).current_tracer()
    with tracer.span("request", "trace"):
        result = await graph.ainvoke(initial_state(REQUEST, "demo-trace-01"),
                                     config={"recursion_limit": 20})
    path = flush_trace()
    budget = __import__("app.agent.guards", fromlist=["current_budget"]).current_budget()

    print(f"status={result.get('status')}  tools_used={budget.tools_used}  "
          f"tokens={budget.tokens_used}  elapsed={budget.elapsed_ms()}ms")
    print(f"trace file: {path}")
    for line in path.read_text(encoding="utf-8").splitlines()[:8]:
        import json
        span = json.loads(line)
        parent = span["parent_id"] or "-"
        print(f"  {span['kind']:<5} {span['name']:<22} {span['ms']:>4}ms parent={parent}")
    reset_trace()
    reset_budget()


async def part2_recursion() -> None:
    print("\n" + "=" * 68)
    print("Part 2 深度闸：A→B→A，recursion_limit=3")
    print("=" * 68)
    from typing import TypedDict
    from langgraph.graph import END, START, StateGraph

    class S(TypedDict, total=False):
        n: int

    async def a(state):
        return {"n": state.get("n", 0) + 1}

    async def b(state):
        return {"n": state.get("n", 0) + 1}

    g = StateGraph(S)
    g.add_node("a", a)
    g.add_node("b", b)
    g.add_edge(START, "a")
    g.add_edge("a", "b")
    g.add_edge("b", "a")     # 故意成环

    try:
        await g.compile().ainvoke({"n": 0}, config={"recursion_limit": 3})
        print("居然跑完了（不应该）")
    except Exception as exc:
        print(f"拦住：{type(exc).__name__}: {str(exc)[:120]}")


async def part3_tool_dedupe() -> None:
    print("\n" + "=" * 68)
    print("Part 3 动作闸：同一工具同参数第二次调用")
    print("=" * 68)
    start_budget(max_tools=10)
    toolbox = GuardedToolbox(MockToolbox("happy"))
    await toolbox.search_pois(REQUEST)
    try:
        await toolbox.search_pois(REQUEST)
        print("第二次居然通过了（不应该）")
    except ToolCallRejected as exc:
        print(f"拦住：{type(exc).__name__}: {exc}")
    finally:
        reset_budget()


async def part4_deadline() -> None:
    print("\n" + "=" * 68)
    print("Part 4 成本闸：把 started_at 往前拨 1 秒（deadline 100ms）")
    print("=" * 68)
    budget = start_budget(deadline_ms=100)
    budget.started_at -= 1.0
    try:
        check_deadline()
        print("居然没触发（不应该）")
    except BudgetExceeded as exc:
        print(f"拦住：{type(exc).__name__}: {exc}")
    finally:
        reset_budget()


async def main() -> None:
    await part1_trace()
    await part2_recursion()
    await part3_tool_dedupe()
    await part4_deadline()


if __name__ == "__main__":
    asyncio.run(main())
