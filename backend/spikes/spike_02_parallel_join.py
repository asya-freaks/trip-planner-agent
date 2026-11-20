"""Spike 02：验证三件事
  1) fan-out 是不是真并行（总耗时 ≈ 最慢那一路，而不是三路之和）
  2) join 是不是"等三路都回来"才继续
  3) Annotated[list, operator.add] 能不能让三个节点安全地往同一个 trace 字段追加

运行：cd backend && .venv\\Scripts\\python.exe spikes\\02_parallel_join.py
"""

import asyncio
import operator
import time
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph


class State(TypedDict, total=False):
    t0: float
    # 三个并行节点 + intake + join 都会写 trace：必须用 reducer，否则同一 step 多次写入会报错
    trace: Annotated[list[str], operator.add]


def make_branch(name: str, seconds: float):
    async def node(state: State) -> dict:
        await asyncio.sleep(seconds)          # 模拟一次网络 IO（高德接口）
        return {"trace": [f"   {name}: 睡了 {seconds}s, 完成于 +{time.perf_counter() - state['t0']:.2f}s"]}

    node.__name__ = name
    return node


async def intake(state: State) -> dict:
    return {"t0": time.perf_counter(), "trace": ["intake: 记录起点"]}


async def join(state: State) -> dict:
    return {"trace": [f"join: 三路都回来了, 此刻 +{time.perf_counter() - state['t0']:.2f}s"]}


def build():
    g = StateGraph(State)
    g.add_node("intake", intake)
    branches = {"poi": 1.0, "weather": 0.6, "hotel": 0.3}
    for name, seconds in branches.items():
        g.add_node(name, make_branch(name, seconds))

    g.add_node("join", join)
    g.add_edge(START, "intake")
    for name in branches:
        g.add_edge("intake", name)      # fan-out：三条边同时出发
        g.add_edge(name, "join")        # join：三个入边
    g.add_edge("join", END)
    return g.compile(), sum(branches.values())


async def main():
    app, sequential = build()
    start = time.perf_counter()
    out = await app.ainvoke({"trace": []})
    total = time.perf_counter() - start

    print("---- trace ----")
    for line in out["trace"]:
        print(line)
    print("---- 结论 ----")
    print(f"并行实际耗时      : {total:.2f}s")
    print(f"三路串行的话会是  : {sequential:.2f}s")
    print(f"trace 条数        : {len(out['trace'])} （预期 5 = intake + 3 路 + join）")


if __name__ == "__main__":
    asyncio.run(main())
