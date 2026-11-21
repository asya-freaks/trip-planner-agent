"""A4：把真 LLM 接进图，并验证"repair 用 LLM 纠错"这条路径。

故意制造一个机械修复改不动的错误：第一次 compose 返回的日期整体错位一天。
于是链路必须是：

  compose（错日期）→ validate（3 条"日期错误"）→ repair
      ├─ mechanical_repair：改不动日期（它只丢坏数据/补餐/重算预算）
      ├─ 再校验：还有错
      └─ 带 errors + 当前版本摘要 再问模型一次（第 2 次调用）
  → validate → ok

运行：cd backend && .venv\\Scripts\\python.exe spikes\\15_graph_repair_llm.py
"""

import asyncio
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from langchain_openai import ChatOpenAI

from app.agent.graph import build_graph, initial_state
from app.agent.llm_composer import LlmComposer
from app.agent.state import PoiCandidate
from app.models.schemas import TripRequest, WeatherInfo

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "beijing.json"


class FixtureToolbox:
    """离线工具箱：形状与 AmapToolbox 一致，但读夹具、不联网。"""

    def __init__(self, path: Path) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        self.pois = [PoiCandidate(**p) for p in data["pois"]]
        self.hotels = [PoiCandidate(**h) for h in data["hotels"]]
        self.weather = [WeatherInfo(**w) for w in data["weather"]]

    async def search_pois(self, request: TripRequest) -> list[PoiCandidate]:
        return self.pois

    async def fetch_weather(self, request: TripRequest) -> list[WeatherInfo]:
        return [w for w in self.weather if request.start_date <= w.date <= request.end_date]

    async def search_hotels(self, request: TripRequest) -> list[PoiCandidate]:
        return self.hotels


class FaultyComposer:
    """第一次生成时把日期整体后移一天，逼出 repair 的模型修复路径。"""

    def __init__(self, inner: LlmComposer, shift_days: int = 1) -> None:
        self.inner = inner
        self.shift_days = shift_days
        self.calls = 0

    @property
    def last_usage(self) -> dict[str, int]:
        """包装器必须透传这个属性，否则图取不到 token（我第一版就漏了）。"""
        return self.inner.last_usage

    @property
    def last_prompt(self) -> str:
        return self.inner.last_prompt

    async def compose(self, request, attractions, weather, hotels, feedback, current=None):
        self.calls += 1
        plan = await self.inner.compose(request, attractions, weather, hotels, feedback, current)
        if self.calls == 1 and not feedback:
            shifted = [
                day.model_copy(
                    update={
                        "date": (
                            date.fromisoformat(day.date) + timedelta(days=self.shift_days)
                        ).isoformat()
                    }
                )
                for day in plan.days
            ]
            plan = plan.model_copy(update={"days": shifted})
        return plan


async def main() -> None:
    request = TripRequest(
        city="北京", start_date="2026-11-21", end_date="2026-11-23", travel_days=3,
        transportation="公共交通", accommodation="经济型酒店",
        preferences=["历史文化"], free_text_input="希望节奏慢一点",
    )

    inner = LlmComposer(
        ChatOpenAI(
            model=os.getenv("LLM_MODEL_ID"),
            api_key=os.getenv("LLM_API_KEY"),
            base_url=os.getenv("LLM_BASE_URL"),
            temperature=0.3,
            timeout=120,
            max_retries=0,
        )
    )
    composer = FaultyComposer(inner)
    graph = build_graph(FixtureToolbox(FIXTURE), composer)

    result = await graph.ainvoke(initial_state(request), config={"recursion_limit": 20})

    print("status:", result.get("status"))
    print("compose 调用次数:", composer.calls)
    print("token_usage:", result.get("token_usage"))
    print("validation_errors:", result.get("validation_errors"))
    print("\nrepair 记录:")
    for note in result.get("errors", []):
        print("  -", note)

    print("\ntrace:")
    for item in result.get("trace", []):
        print(f"  [{'OK ' if item['ok'] else 'ERR'}] {item['tool']:<18} {item['ms']:>5}ms {item['error'] or ''}")

    draft = result.get("draft")
    if draft:
        print("\n最终行程:")
        for day in draft.days:
            print(f"  {day.date}(day_index={day.day_index}) " + "、".join(a.name for a in day.attractions))

    print("\n--- 第 2 次（修复）调用的提示词结尾 900 字符 ---")
    print(composer.last_prompt[-900:])


if __name__ == "__main__":
    asyncio.run(main())
