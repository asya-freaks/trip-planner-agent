"""Spike 05：直连 amap-mcp-server，把工具清单与原始返回落盘成 JSON 供分析。

用法（pydantic 必须钉住，否则老版本 mcp 会 ImportError）：
  python spikes\\spike_05_amap_mcp_probe.py --with "pydantic<2.12" amap-mcp-server

产物：
  spikes/_amap_tools.json          16 个工具的 name/description/inputSchema
  spikes/_amap_text_search.json    POI 搜索原始返回
  spikes/_amap_weather.json        天气原始返回
  spikes/_amap_detail.json         POI 详情原始返回（取搜索结果的第一个 id）
"""

import asyncio
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
load_dotenv(HERE.parent / ".env")
KEY = os.getenv("AMAP_API_KEY")


def dump(name: str, payload) -> None:
    (HERE / f"_amap_{name}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def as_text(result) -> str:
    parts = []
    for item in result.content:
        text = getattr(item, "text", None)
        if text:
            parts.append(text)
    return "\n".join(parts)


async def probe():
    args = sys.argv[1:] or ["amap-mcp-server"]
    env = dict(os.environ)
    env["AMAP_MAPS_API_KEY"] = KEY or ""
    print("cmd: uvx " + " ".join(args), flush=True)

    async with stdio_client(StdioServerParameters(command="uvx", args=args, env=env)) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()

            tools = await session.list_tools()
            dump("tools", [t.model_dump() for t in tools.tools])
            print(f"tools: {len(tools.tools)} ->", ", ".join(t.name for t in tools.tools), flush=True)

            search = await session.call_tool("maps_text_search", {"keywords": "故宫", "city": "北京"})
            search_text = as_text(search)
            dump("text_search", {"isError": search.isError, "text": search_text})
            print(f"text_search: isError={search.isError} len={len(search_text)}", flush=True)
            print(search_text[:400], flush=True)

            weather = await session.call_tool("maps_weather", {"city": "北京"})
            weather_text = as_text(weather)
            dump("weather", {"isError": weather.isError, "text": weather_text})
            print(f"weather: isError={weather.isError} len={len(weather_text)}", flush=True)
            print(weather_text[:400], flush=True)

            try:
                data = json.loads(search_text)
                first = (data.get("pois") or [{}])[0]
                poi_id = first.get("id")
            except Exception:
                poi_id = None

            if poi_id:
                detail = await session.call_tool("maps_search_detail", {"id": poi_id})
                detail_text = as_text(detail)
                dump("detail", {"isError": detail.isError, "text": detail_text})
                print(f"detail({poi_id}): isError={detail.isError} len={len(detail_text)}", flush=True)
                print(detail_text[:400], flush=True)
            else:
                print("detail: skipped (no poi id parsed)", flush=True)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(probe(), timeout=240))
