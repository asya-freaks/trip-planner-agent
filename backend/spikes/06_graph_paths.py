"""阶段 1 / A2：跑三条路径，看状态怎么流动、trace 记了什么。

  happy     : 三路都正常 → compose → validate 通过 → END
  repair    : 模型把某个景点坐标填成 0,0 → validate 抓到 → repair 丢掉 → 再校验通过
  degraded  : 景点与酒店都为空 + 天气超时 → validate 失败 → repair 改不动 → 降级返回

运行：cd backend && .venv\\Scripts\\python.exe spikes\\06_graph_paths.py
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.graph import build_graph, initial_state
from app.agent.tools import MockComposer, MockToolbox
from app.models.schemas import TripRequest

REQUEST = TripRequest(
    city="北京",
    start_date="2026-11-21",
    end_date="2026-11-23",
    travel_days=3,
    transportation="公共交通",
    accommodation="经济型酒店",
    preferences=["历史文化", "美食"],
    free_text_input="希望节奏慢一点",
)


async def run(scenario: str) -> None:
    graph = build_graph(MockToolbox(scenario), MockComposer())
    result = await graph.ainvoke(initial_state(REQUEST), config={"recursion_limit": 20})

    print("=" * 72)
    print(f"scenario = {scenario}")
    print(f"status   = {result.get('status')}")
    print(f"trace_id = {result.get('trace_id')}")
    print(f"validation_errors = {result.get('validation_errors')}")
    print(f"errors   = {result.get('errors')}")

    print("trace:")
    for item in result.get("trace", []):
        flag = "OK " if item["ok"] else "ERR"
        print(f"  [{flag}] {item['tool']:<22} {item['ms']:>4}ms  {item['error'] or ''}")

    draft = result.get("draft")
    if draft:
        print(f"days = {len(draft.days)}  预算 = {draft.budget.total if draft.budget else None}")
        for day in draft.days:
            names = "、".join(a.name for a in day.attractions) or "-"
            print(f"  {day.date}  景点: {names}")
    else:
        print("days = 0（没有草案）")
    print()


async def main() -> None:
    for scenario in ("happy", "repair", "degraded"):
        await run(scenario)


if __name__ == "__main__":
    asyncio.run(main())
