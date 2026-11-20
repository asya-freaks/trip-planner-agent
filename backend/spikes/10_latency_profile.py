"""A3-1 诊断 2：把"结构"和"噪声"分开。

同一会话内，交替测量：
  * 3 次 maps_text_search（怀疑是瓶颈，且波动大）
  * 3 次 maps_search_detail（怀疑稳定在 0.5s）
  * 2 次 maps_weather

目的：判断慢是"接口本身慢"还是"网络/限流抖动"，决定要不要加缓存。
运行：cd backend && .venv\\Scripts\\python.exe spikes\\10_latency_profile.py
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

from app.agent.mcp_client import AmapMcpSession


async def timed(label: str, coro) -> tuple[str, float]:
    started = time.perf_counter()
    await coro
    elapsed = time.perf_counter() - started
    print(f"  {label:<26} {elapsed:6.2f}s")
    return label, elapsed


async def main() -> None:
    session = AmapMcpSession(api_key=os.getenv("AMAP_API_KEY", ""))
    await session.start()
    try:
        print("text_search:")
        search_times = []
        for i in range(3):
            _, t = await timed(f"text_search #{i + 1}", session.call_tool(
                "maps_text_search", {"keywords": "景点", "city": "北京", "citylimit": "true"}))
            search_times.append(t)

        text = await session.call_tool("maps_text_search", {"keywords": "景点", "city": "北京", "citylimit": "true"})
        ids = [p["id"] for p in json.loads(text).get("pois", [])][:3]

        print("search_detail:")
        detail_times = []
        for i, poi_id in enumerate(ids):
            _, t = await timed(f"detail #{i + 1}", session.call_tool("maps_search_detail", {"id": poi_id}))
            detail_times.append(t)

        print("weather:")
        for i in range(2):
            await timed(f"weather #{i + 1}", session.call_tool("maps_weather", {"city": "北京"}))

        print(f"\ntext_search: min={min(search_times):.2f} max={max(search_times):.2f} avg={sum(search_times) / 3:.2f}")
        print(f"detail     : min={min(detail_times):.2f} max={max(detail_times):.2f} avg={sum(detail_times) / 3:.2f}")
    finally:
        await session.close()


if __name__ == "__main__":
    asyncio.run(main())
