"""审计实战：把真实生成的行程过一遍"引用校验 + 依据校验"，再造一个坏例子。

Part 1  真实生成（带 4 条资料）→ 打印审计结果
Part 2  合成一个"引用不存在的资料"的坏行程 → 展示阻断
Part 3  合成一个"无资料却断言 16:00"的坏行程 → 展示告警

运行：cd backend && HF_HUB_OFFLINE=1 .venv\\Scripts\\python.exe spikes\\26_audit_demo.py
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from langchain_openai import ChatOpenAI

from app.agent.llm_composer import LlmComposer
from app.agent.nodes import build_rag_queries
from app.agent.rag.index import KnowledgeIndex
from app.agent.rag.loader import load_cards
from app.agent.rag.retriever import Retriever
from app.agent.rules import audit_citations, audit_grounding
from app.agent.state import PoiCandidate
from app.models.schemas import DayPlan, Hotel, TripPlan, TripRequest

ROOT = Path(__file__).resolve().parents[1]


def synthetic(text: str) -> TripPlan:
    day = DayPlan(date="2026-11-21", day_index=0, description=text, transportation="公共交通",
                  accommodation="经济型酒店", hotel=Hotel(name="某酒店"), attractions=[], meals=[])
    return TripPlan(city="北京", start_date="2026-11-21", end_date="2026-11-21", days=[day],
                    weather_info=[], overall_suggestions=text)


async def main() -> None:
    cards = load_cards(ROOT / "data" / "knowledge" / "beijing.json", verified_only=True)
    retriever = Retriever(KnowledgeIndex.build(cards, cache_dir=ROOT / ".cache" / "rag"))

    request = TripRequest(city="北京", start_date="2026-11-21", end_date="2026-11-21", travel_days=1,
                          transportation="公共交通", accommodation="经济型酒店",
                          preferences=["历史文化"], free_text_input="")
    pois = [
        PoiCandidate(poi_id="BJ-1", name="故宫博物院", address="景山前街4号", typecode="1102",
                     longitude=116.397029, latitude=39.917839, rating=4.9),
        PoiCandidate(poi_id="BJ-2", name="中国国家博物馆", address="东长安街16号", typecode="1401",
                     longitude=116.401304, latitude=39.905374, rating=4.9),
    ]
    references = [
        {"id": d.card.id, "title": d.card.title, "text": d.card.text,
         "score": round(d.score, 3), "source": d.card.source}
        for d in retriever.search(build_rag_queries(request, pois), city="北京")
    ]

    composer = LlmComposer(
        ChatOpenAI(model=os.getenv("LLM_MODEL_ID"), api_key=os.getenv("LLM_API_KEY"),
                   base_url=os.getenv("LLM_BASE_URL"), temperature=0.3, timeout=120, max_retries=0)
    )
    draft = await composer.compose(request, pois, [], [], [], references=references)

    print("=" * 70)
    print("Part 1 真实生成（带资料）")
    print("=" * 70)
    print("references:", [ref["id"] for ref in references])
    print("阻断级（引用不存在）:", audit_citations(draft, references) or "无")
    print("告警级（断言无依据）:", audit_grounding(draft, references) or "无")
    print("overall_suggestions:", draft.overall_suggestions[:220])

    print("\n" + "=" * 70)
    print("Part 2 合成坏例：引用 [bj-999]")
    print("=" * 70)
    bad1 = synthetic("故宫周一闭馆[bj-999]，请提前预约。")
    print("阻断级:", audit_citations(bad1, references))

    print("\n" + "=" * 70)
    print("Part 3 合成坏例：无资料却断言 16:00 与周一闭馆")
    print("=" * 70)
    bad2 = synthetic("故宫周一闭馆，16:00 停止入场，门票 60 元。")
    print("告警级:", audit_grounding(bad2, []))


if __name__ == "__main__":
    asyncio.run(main())
