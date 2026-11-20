"""Spike 03：反证——两个并行节点写同一个"没有 reducer"的字段会怎样。

目的：让你亲眼看到那条规则，而不是背文档。
预期：抛 InvalidUpdateError（或等价错误），提示同一 step 只能给该 key 一个值。

运行：cd backend && .venv\\Scripts\\python.exe spikes\\03_same_key_no_reducer.py
"""

import asyncio
from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class State(TypedDict, total=False):
    errors: list[str]        # 注意：没有 Annotated，也就没有 reducer


async def a(state: State) -> dict:
    return {"errors": ["来自节点 a 的错误"]}


async def b(state: State) -> dict:
    return {"errors": ["来自节点 b 的错误"]}


def build():
    g = StateGraph(State)
    g.add_node("a", a)
    g.add_node("b", b)
    g.add_edge(START, "a")   # a、b 是同一 step 的并行分支
    g.add_edge(START, "b")
    g.add_edge("a", END)
    g.add_edge("b", END)
    return g.compile()


async def main():
    app = build()
    try:
        out = await app.ainvoke({"errors": []})
        print("没有报错，实际结果：", out)
        print("=> 当前版本的行为是'后写覆盖/静默丢失'，同样不能用，必须加 reducer")
    except Exception as exc:
        print("按预期失败：", type(exc).__name__)
        print("-" * 60)
        print(str(exc)[:600])


if __name__ == "__main__":
    asyncio.run(main())
