"""A3 收口：真实工具箱 + 真实 LLM，1 天行程。

打印：
  * 各阶段耗时（搜索 / 生成 / 总）
  * token 消耗
  * 事实回填的统计（改了几处坐标、丢了几个编造景点、算了几个距离）
  * 最终 TripPlan 的 JSON
  * validate 结果

运行：cd backend && .venv\\Scripts\\python.exe spikes\\13_llm_composer.py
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

from app.agent.amap_toolbox import AmapToolbox
from app.agent.llm_composer import LlmComposer
from app.agent.mcp_client import AmapMcpSession
from app.agent.rules import validate_plan
from app.models.schemas import TripRequest

REQUEST = TripRequest(
    city="北京",
    start_date="2026-11-21",
    end_date="2026-11-21",
    travel_days=1,
    transportation="公共交通",
    accommodation="经济型酒店",
    preferences=["历史文化"],
    free_text_input="",
)


async def main() -> None:
    session = AmapMcpSession(api_key=os.getenv("AMAP_API_KEY", ""))
    await session.start()
    toolbox = AmapToolbox(session)
    composer = LlmComposer(
        ChatOpenAI(
            model=os.getenv("LLM_MODEL_ID"),
            api_key=os.getenv("LLM_API_KEY"),
            base_url=os.getenv("LLM_BASE_URL"),
            temperature=0.3,
            timeout=90,
            max_retries=0,
        )
    )

    try:
        total_started = time.perf_counter()

        started = time.perf_counter()
        pois = await toolbox.search_pois(REQUEST)
        pois_seconds = time.perf_counter() - started

        started = time.perf_counter()
        weather = await toolbox.fetch_weather(REQUEST)
        weather_seconds = time.perf_counter() - started

        started = time.perf_counter()
        hotels = await toolbox.search_hotels(REQUEST)
        hotels_seconds = time.perf_counter() - started

        print(f"toolbox: pois {pois_seconds:.1f}s / weather {weather_seconds:.1f}s / hotels {hotels_seconds:.1f}s")
        print(f"candidates: {len(pois)} pois, {len(weather)} weather, {len(hotels)} hotels")

        started = time.perf_counter()
        draft = await composer.compose(REQUEST, pois, weather, hotels, [])
        compose_seconds = time.perf_counter() - started
        total_seconds = time.perf_counter() - total_started

        print(f"compose: {compose_seconds:.1f}s   total: {total_seconds:.1f}s")
        print("usage:", composer.last_usage)
        print("fact fixes:", composer.last_stats)

        errors = validate_plan(draft, REQUEST)
        print("validate:", errors or "通过")

        print("\n===== TripPlan JSON =====")
        payload = draft.model_dump(mode="json")
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        print(text[:3500])
        print(f"\n(JSON 共 {len(text)} 字符)")
    finally:
        await session.close()


if __name__ == "__main__":
    asyncio.run(main())
