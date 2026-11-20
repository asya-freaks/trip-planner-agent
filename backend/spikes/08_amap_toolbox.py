"""A3-1 step 2：用真实高德数据验证工具箱。

检查：
  1. 搜出来的候选：数量、名称、是否还有"检票处"这类子点位
  2. 每个候选是否补到了坐标/评分/营业时间
  3. 天气覆盖：行程 3 天，高德只给 4 天预报，看能覆盖几天
  4. 酒店：数量 + 坐标
  5. 端到端：把真实工具箱接进图，用 MockComposer 跑一遍（不花钱）

运行：cd backend && .venv\\Scripts\\python.exe spikes\\08_amap_toolbox.py
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from app.agent.amap_toolbox import AmapToolbox
from app.agent.graph import build_graph, initial_state
from app.agent.mcp_client import AmapMcpSession
from app.agent.tools import MockComposer
from app.models.schemas import TripRequest

REQUEST = TripRequest(
    city="北京",
    start_date="2026-11-21",
    end_date="2026-11-23",
    travel_days=3,
    transportation="公共交通",
    accommodation="经济型酒店",
    preferences=["历史文化"],
    free_text_input="",
)


async def main() -> None:
    session = AmapMcpSession(api_key=os.getenv("AMAP_API_KEY", ""))
    await session.start()
    toolbox = AmapToolbox(session)
    try:
        print("===== 1. 景点候选 =====")
        pois = await toolbox.search_pois(REQUEST)
        print(f"候选数: {len(pois)}")
        for poi in pois:
            flag = "OK " if (poi.longitude and poi.latitude) else "NO-COORD"
            print(f"  [{flag}] {poi.name:<18} {poi.longitude},{poi.latitude}  rating={poi.rating} type={poi.typecode}")

        bad = [p.name for p in pois if any(w in p.name for w in ("检票", "入口", "停车场", "寄存"))]
        print(f"\n子点位残留: {bad or '无'}")

        print("\n===== 2. 天气覆盖 =====")
        weather = await toolbox.fetch_weather(REQUEST)
        print(f"覆盖 {len(weather)}/{REQUEST.travel_days} 天")
        for w in weather:
            print(f"  {w.date} {w.day_weather}/{w.night_weather} {w.day_temp}~{w.night_temp}°C {w.wind_direction}{w.wind_power}")

        print("\n===== 3. 酒店 =====")
        hotels = await toolbox.search_hotels(REQUEST)
        print(f"酒店数: {len(hotels)}")
        for h in hotels:
            print(f"  {h.name:<16} {h.longitude},{h.latitude} rating={h.rating}")

        print("\n===== 4. 端到端（真实工具 + MockComposer，不调 LLM）=====")
        graph = build_graph(toolbox, MockComposer())
        result = await graph.ainvoke(initial_state(REQUEST), config={"recursion_limit": 20})
        print("status:", result.get("status"))
        print("errors:", result.get("errors"))
        print("validation_errors:", result.get("validation_errors"))
        for item in result.get("trace", []):
            print(f"  [{'OK ' if item['ok'] else 'ERR'}] {item['tool']:<22} {item['ms']:>4}ms {item['error'] or ''}")
        draft = result.get("draft")
        if draft:
            for day in draft.days:
                print(f"  {day.date}  {len(day.attractions)} 个景点: " + "、".join(a.name for a in day.attractions))
    finally:
        await session.close()


if __name__ == "__main__":
    asyncio.run(main())
