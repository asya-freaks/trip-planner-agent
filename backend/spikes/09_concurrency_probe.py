"""A3-1 诊断：MCP 服务端到底能不能并发处理请求？

测三件事：
  1. 单次 maps_text_search 的耗时
  2. 6 个 maps_search_detail 串行 vs 并发 的耗时对比
  3. 结论：服务端是串行还是并发

这决定我们"并发补全 8 个 POI"的优化有没有意义。
运行：cd backend && .venv\\Scripts\\python.exe spikes\\09_concurrency_probe.py
"""

import asyncio
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from app.agent.mcp_client import AmapMcpSession


async def main() -> None:
    session = AmapMcpSession(api_key=os.getenv("AMAP_API_KEY", ""))
    await session.start()
    try:
        started = time.perf_counter()
        text = await session.call_tool(
            "maps_text_search", {"keywords": "景点", "city": "北京", "citylimit": "true"}
        )
        print(f"1) 单次 text_search: {time.perf_counter() - started:.2f}s")

        import json

        ids = [p["id"] for p in json.loads(text).get("pois", [])][:6]
        print(f"   取到 {len(ids)} 个 id")

        started = time.perf_counter()
        for poi_id in ids:
            await session.call_tool("maps_search_detail", {"id": poi_id})
        serial = time.perf_counter() - started
        print(f"2) 6 次 detail 串行: {serial:.2f}s  (平均 {serial / len(ids):.2f}s/次)")

        started = time.perf_counter()
        await asyncio.gather(
            *(session.call_tool("maps_search_detail", {"id": poi_id}) for poi_id in ids)
        )
        concurrent = time.perf_counter() - started
        print(f"3) 6 次 detail 并发: {concurrent:.2f}s  (平均 {concurrent / len(ids):.2f}s/次)")

        speedup = serial / concurrent if concurrent else 0
        print(f"\n加速比 = {speedup:.2f}x")
        if speedup < 1.5:
            print("=> 服务端基本是串行处理，客户端并发拿不到收益")
        else:
            print("=> 服务端支持并发，客户端并发有效")
    finally:
        await session.close()


if __name__ == "__main__":
    asyncio.run(main())
