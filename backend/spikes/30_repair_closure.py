"""验证修复：只有"周一闭馆冲突"时，repair 必须带错误清单去问模型。

场景：
  第一次生成把故宫排在 2026-11-23（周一）
  → validate 发现"周一闭馆冲突"
  → 机械修复改不动日期
  → repair 带上错误清单调用模型（修复前这里会直接降级）
  → 模型把故宫挪到 11-22
  → validate 通过

运行：cd backend && HF_HUB_OFFLINE=1 .venv\\Scripts\\python.exe spikes\\30_repair_closure.py
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.fixture_toolbox import FixtureToolbox
from app.agent.graph import build_graph, initial_state
from app.agent.rag.loader import Card
from app.agent.rag.retriever import RetrievedDoc
from app.agent.rules import recompute_budget
from app.agent.trace import flush_trace, reset_trace, start_trace
from app.models.schemas import Attraction, DayPlan, Hotel, Location, Meal, TripPlan, TripRequest

ROOT = Path(__file__).resolve().parents[1]
REQUEST = TripRequest(
    city="北京", start_date="2026-11-22", end_date="2026-11-23", travel_days=2,
    transportation="公共交通", accommodation="经济型酒店", preferences=[], free_text_input="",
)


def make_day(date_str: str, name: str, lon: float, lat: float) -> DayPlan:
    return DayPlan(
        date=date_str, day_index=0, description=f"{name}一日",
        transportation="公共交通", accommodation="经济型酒店",
        hotel=Hotel(name="北京饭店"),
        attractions=[Attraction(name=name, address="某地址",
                                location=Location(longitude=lon, latitude=lat),
                                visit_duration=180, description="", category="历史")],
        meals=[Meal(type="breakfast", name="早餐"), Meal(type="lunch", name="午餐"),
               Meal(type="dinner", name="晚餐")],
    )


def make_plan(days):
    return TripPlan(city="北京", start_date="2026-11-22", end_date="2026-11-23",
                    days=days, weather_info=[], overall_suggestions="",
                    budget=recompute_budget(days))


class FlakyComposer:
    """第一次把故宫排周一，收到错误清单后改到周日。"""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.last_usage: dict = {}

    async def compose(self, request, attractions, weather, hotels, feedback,
                      references=None, current=None):
        self.calls.append(list(feedback))
        if not feedback:
            days = [make_day("2026-11-22", "天安门广场", 116.397755, 39.903182),
                    make_day("2026-11-23", "故宫博物院", 116.397029, 39.917839)]
        else:
            days = [make_day("2026-11-22", "故宫博物院", 116.397029, 39.917839),
                    make_day("2026-11-23", "天安门广场", 116.397755, 39.903182)]
        return make_plan(days)


class FakeRetriever:
    def search(self, queries, city=None, **kwargs):
        card = Card(id="bj-001", city="北京", topic="开放时间", title="故宫周一闭馆",
                    text="故宫博物院除法定节假日外，周一全天闭馆。", tags=(), source="官方公告")
        return [RetrievedDoc(card=card, score=0.8)]


async def main() -> None:
    composer = FlakyComposer()
    start_trace("repair-closure")
    graph = build_graph(FixtureToolbox(ROOT / "spikes" / "fixtures" / "beijing.json"),
                        composer, FakeRetriever())
    result = await graph.ainvoke(initial_state(REQUEST, "repair-closure"),
                                 config={"recursion_limit": 20})
    flush_trace()

    print("status:", result.get("status"))
    print("compose/repair 调用次数:", len(composer.calls))
    print("第 1 次 feedback:", composer.calls[0] or "（空，首次生成）")
    print("第 2 次 feedback:", composer.calls[1][:3] if len(composer.calls) > 1 else "（没有第 2 次）")
    print("最终行程:")
    for day in (result.get("draft").days if result.get("draft") else []):
        print(f"  {day.date} " + "、".join(a.name for a in day.attractions))
    print("trace:")
    for item in result.get("trace", []):
        print(f"  [{'OK ' if item['ok'] else 'ERR'}] {item['tool']}")
    reset_trace()


if __name__ == "__main__":
    asyncio.run(main())
