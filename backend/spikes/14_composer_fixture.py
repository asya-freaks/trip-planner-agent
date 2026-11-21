"""A3：LlmComposer 的 1 天实验（离线夹具 + 真实 LLM）。

为什么用夹具：高德接口此刻从 0.7s 退化到 43s（外部降级），
夹具是昨天真实抓取的数据，把"外部网络"这个变量隔离掉，只验证"模型 + 事实回填"。

打印：token / 耗时 / 回填统计 / validate / 最终 JSON
运行：cd backend && .venv\\Scripts\\python.exe spikes\\14_composer_fixture.py
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from langchain_openai import ChatOpenAI

from app.agent.llm_composer import LlmComposer
from app.agent.rules import validate_plan
from app.agent.state import PoiCandidate
from app.models.schemas import TripRequest, WeatherInfo

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "beijing.json"


def load_fixture():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    pois = [PoiCandidate(**p) for p in data["pois"]]
    hotels = [PoiCandidate(**h) for h in data["hotels"]]
    weather = [WeatherInfo(**w) for w in data["weather"]]
    return pois, hotels, weather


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


async def run_case(title: str, request: TripRequest, feedback=None) -> None:
    pois, hotels, weather = load_fixture()
    composer = build_composer()

    print("=" * 74)
    print(title)
    print("=" * 74)

    started = time.perf_counter()
    try:
        draft = await composer.compose(request, pois, weather, hotels, feedback or [])
    except Exception as exc:
        print(f"compose 失败: {type(exc).__name__}: {str(exc)[:400]}")
        return
    elapsed = time.perf_counter() - started

    print(f"耗时: {elapsed:.1f}s")
    print(f"usage: {composer.last_usage}")
    print(f"回填: {composer.last_stats}")

    errors = validate_plan(draft, request)
    print(f"validate: {errors or '通过'}")

    for day in draft.days:
        print(f"\n{day.date}  交通={day.transportation}  住宿={day.accommodation}")
        for attraction in day.attractions:
            print(f"  - {attraction.name}  ({attraction.location.longitude},{attraction.location.latitude})  "
                  f"门票={attraction.ticket_price} 时长={attraction.visit_duration}min")
        if day.hotel:
            print(f"  酒店: {day.hotel.name}  {day.hotel.price_range}  {day.hotel.distance}")
        print("  餐:", [(m.type, m.name, m.estimated_cost) for m in day.meals])

    print("\n--- JSON（前 2200 字符）---")
    text = json.dumps(draft.model_dump(mode="json"), ensure_ascii=False, indent=2)
    print(text[:2200])
    print(f"(共 {len(text)} 字符)\n")


async def main() -> None:
    day1 = TripRequest(
        city="北京", start_date="2026-11-21", end_date="2026-11-21", travel_days=1,
        transportation="公共交通", accommodation="经济型酒店",
        preferences=["历史文化"], free_text_input="",
    )
    day3 = TripRequest(
        city="北京", start_date="2026-11-21", end_date="2026-11-23", travel_days=3,
        transportation="公共交通", accommodation="经济型酒店",
        preferences=["历史文化"], free_text_input="希望节奏慢一点",
    )
    await run_case("1 天行程（离线夹具 + 真实 LLM）", day1)
    await run_case("3 天行程（大 schema 压力测试）", day3)


if __name__ == "__main__":
    asyncio.run(main())
