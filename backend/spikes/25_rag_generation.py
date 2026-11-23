"""RAG 注入效果实测：有资料 / 无资料 / 库里没有的城市。

三个 case 用同一个 composer、同一套 prompt 模板，只改 references：
  A 北京 + 真实检索结果（4 条）
  B 北京 + 强制空（模拟检索失败）
  C 上海 + 空（知识库只有北京，city 过滤后必然为空）

观察：
  1. 模型有没有引用 [bj-xxx]
  2. token 差多少
  3. 无资料时会不会断言"周一闭馆/几点开门/门票多少"

运行：cd backend && HF_HUB_OFFLINE=1 .venv\\Scripts\\python.exe spikes\\25_rag_generation.py
"""

import asyncio
import os
import re
import sys
import time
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
from app.agent.state import PoiCandidate
from app.models.schemas import TripRequest, WeatherInfo

ROOT = Path(__file__).resolve().parents[1]

# 断言检测：只在"无资料"时才有意义
SPECIFIC_PATTERNS = {
    "周一闭馆": r"周一闭馆",
    "具体时刻": r"\d{1,2}[:：]\d{2}",
    "门票价格": r"门票\s*\d+\s*元",
    "提前N天": r"提前\s*\d+\s*天",
    "闭馆日": r"周[一二三四五六日]闭馆",
}
CITATION = re.compile(r"\[bj-\d{3}\]")


def build_composer() -> LlmComposer:
    return LlmComposer(
        ChatOpenAI(
            model=os.getenv("LLM_MODEL_ID"),
            api_key=os.getenv("LLM_API_KEY"),
            base_url=os.getenv("LLM_BASE_URL"),
            temperature=0.3,
            timeout=120,
            max_retries=0,
        )
    )


def plan_text(draft) -> str:
    parts = [draft.overall_suggestions]
    for day in draft.days:
        parts.append(day.description)
        parts.extend(a.description for a in day.attractions)
    return "\n".join(parts)


def scan(text: str) -> dict[str, int]:
    return {name: len(re.findall(pattern, text)) for name, pattern in SPECIFIC_PATTERNS.items()}


class ShanghaiToolbox:
    """测试用上海数据（仅为验证"无资料"路径，坐标是公开地标大致位置）。"""

    async def search_pois(self, request):
        return [
            PoiCandidate(poi_id="SH-1", name="外滩", address="中山东一路", typecode="1102",
                         longitude=121.4903, latitude=31.2397, rating=4.8),
            PoiCandidate(poi_id="SH-2", name="豫园", address="福佑路168号", typecode="1102",
                         longitude=121.4921, latitude=31.2272, rating=4.6),
            PoiCandidate(poi_id="SH-3", name="上海博物馆", address="人民大道201号", typecode="1401",
                         longitude=121.4752, latitude=31.2303, rating=4.7),
        ]

    async def fetch_weather(self, request):
        return []

    async def search_hotels(self, request):
        return [PoiCandidate(poi_id="SH-H1", name="和平饭店", address="南京东路20号", typecode="1000",
                             longitude=121.4900, latitude=31.2400, rating=4.8)]


async def run_case(title: str, request, pois, weather, hotels, references) -> None:
    composer = build_composer()
    started = time.perf_counter()
    try:
        draft = await composer.compose(request, pois, weather, hotels, [], references=references)
    except Exception as exc:
        print(f"\n===== {title} =====\n生成失败: {type(exc).__name__}: {str(exc)[:200]}")
        return

    elapsed = time.perf_counter() - started
    text = plan_text(draft)

    print(f"\n{'=' * 72}\n{title}\n{'=' * 72}")
    print(f"耗时 {elapsed:.1f}s  usage={composer.last_usage}")
    print(f"references 条数: {len(references)}")
    print(f"引用标注: {sorted(set(CITATION.findall(text))) or '无'}")
    print(f"具体断言扫描: { {k: v for k, v in scan(text).items() if v} or '无'}")
    print(f"\noverall_suggestions:\n  {draft.overall_suggestions[:400]}")
    if draft.days:
        print(f"\n第1天 description:\n  {draft.days[0].description[:400]}")


async def main() -> None:
    cards = load_cards(ROOT / "data" / "knowledge" / "beijing.json", verified_only=True)
    retriever = Retriever(KnowledgeIndex.build(cards, cache_dir=ROOT / ".cache" / "rag"))

    beijing = TripRequest(
        city="北京", start_date="2026-11-21", end_date="2026-11-23", travel_days=3,
        transportation="公共交通", accommodation="经济型酒店",
        preferences=["历史文化"], free_text_input="希望节奏慢一点",
    )
    beijing_pois = [
        PoiCandidate(poi_id="BJ-1", name="故宫博物院", address="景山前街4号", typecode="1102",
                     longitude=116.397029, latitude=39.917839, rating=4.9),
        PoiCandidate(poi_id="BJ-2", name="中国国家博物馆", address="东长安街16号", typecode="1401",
                     longitude=116.401304, latitude=39.905374, rating=4.9),
        PoiCandidate(poi_id="BJ-3", name="天安门广场", address="东长安街", typecode="1102",
                     longitude=116.397755, latitude=39.903182, rating=4.9),
    ]
    beijing_weather = [
        WeatherInfo(date="2026-11-21", day_weather="晴", night_weather="晴", day_temp=6, night_temp=-3,
                    wind_direction="西南", wind_power="1-3"),
    ]
    beijing_hotels = [
        PoiCandidate(poi_id="BJ-H1", name="北京饭店", address="东长安街33号", typecode="1000",
                     longitude=116.407, latitude=39.909, rating=4.7),
    ]

    refs = retriever.search(build_rag_queries(beijing, beijing_pois), city="北京")
    references = [
        {"id": d.card.id, "title": d.card.title, "text": d.card.text,
         "score": round(d.score, 3), "source": d.card.source}
        for d in refs
    ]

    await run_case("A. 北京 + 真实参考资料", beijing, beijing_pois, beijing_weather, beijing_hotels, references)
    await run_case("B. 北京 + 强制空资料", beijing, beijing_pois, beijing_weather, beijing_hotels, [])

    shanghai = TripRequest(
        city="上海", start_date="2026-11-21", end_date="2026-11-22", travel_days=2,
        transportation="公共交通", accommodation="经济型酒店",
        preferences=["历史文化"], free_text_input="",
    )
    toolbox = ShanghaiToolbox()
    await run_case(
        "C. 上海（知识库没有这个城市）",
        shanghai,
        await toolbox.search_pois(shanghai),
        await toolbox.fetch_weather(shanghai),
        await toolbox.search_hotels(shanghai),
        [],
    )


if __name__ == "__main__":
    asyncio.run(main())
