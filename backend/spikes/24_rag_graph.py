"""A6 图集成验证（离线，不调 LLM）：FixtureToolbox + MockComposer + 真实检索器。

要看到三件事：
  1. retrieve 节点拿到了 references（景点名 query 生效）
  2. trace 顺序符合拓扑：intake → 三路 → retrieve（在 search_pois 之后）→ compose
  3. compose 等齐了四路输入才执行
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.fixture_toolbox import FixtureToolbox
from app.agent.graph import build_graph, initial_state
from app.agent.rag.index import KnowledgeIndex
from app.agent.rag.loader import load_cards
from app.agent.rag.retriever import Retriever
from app.agent.tools import MockComposer
from app.models.schemas import TripRequest

ROOT = Path(__file__).resolve().parents[1]
REQUEST = TripRequest(
    city="北京", start_date="2026-11-21", end_date="2026-11-23", travel_days=3,
    transportation="公共交通", accommodation="经济型酒店",
    preferences=["历史文化"], free_text_input="希望节奏慢一点",
)


async def main() -> None:
    index = KnowledgeIndex.build(
        load_cards(ROOT / "data" / "knowledge" / "beijing.json", verified_only=True),
        cache_dir=ROOT / ".cache" / "rag",
    )
    graph = build_graph(
        FixtureToolbox(ROOT / "spikes" / "fixtures" / "beijing.json"),
        MockComposer(),
        Retriever(index),
    )

    result = await graph.ainvoke(initial_state(REQUEST), config={"recursion_limit": 20})

    print("status:", result.get("status"))
    print("retrieval_miss:", result.get("retrieval_miss"))
    refs = result.get("references", [])
    print(f"references: {len(refs)} 条")
    for ref in refs:
        print(f"  {ref['score']:.3f}  [{ref['id']}] {ref['title']}")

    print("\ntrace（注意 retrieve 出现在 search_pois 之后）:")
    for item in result.get("trace", []):
        print(f"  [{'OK ' if item['ok'] else 'ERR'}] {item['tool']:<20} {item['ms']:>4}ms")

    compose_calls = sum(1 for item in result.get("trace", []) if item["tool"] == "compose")
    validate_calls = sum(1 for item in result.get("trace", []) if item["tool"] == "validate")
    print(f"\ncompose 调用次数: {compose_calls} (期望 1)")
    print(f"validate 调用次数: {validate_calls} (期望 1)")

    draft = result.get("draft")
    if draft:
        print(f"\ndays={len(draft.days)}  预算={draft.budget.total if draft.budget else None}")


if __name__ == "__main__":
    asyncio.run(main())
