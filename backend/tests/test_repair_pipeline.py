"""回归：repair 必须重算"全套"校验（结构 + 引用 + 周一闭馆冲突）。

背景 bug：
  repair 里只调 validate_plan，漏了 audit_citations / audit_closure_conflicts。
  于是只有"引用错误"或"故宫排周一"时 remaining 为空 → 不调模型 →
  机械修复也改不了 → 下一轮同样错 → 直接降级，模型全程不知道自己错在哪。
"""

import asyncio

from app.agent.nodes import Nodes
from app.agent.rules import collect_validation
from app.models.schemas import (
    Attraction,
    DayPlan,
    Hotel,
    Location,
    Meal,
    TripPlan,
    TripRequest,
)

REF = {
    "id": "bj-001",
    "title": "故宫周一闭馆",
    "text": "故宫博物院除法定节假日外，周一全天闭馆。",
    "score": 0.75,
    "source": "官方公告 / 核对于2026-11",
}


def _plan(date_str: str, attraction_name: str = "故宫博物院") -> TripPlan:
    attraction = Attraction(
        name=attraction_name,
        address="景山前街4号",
        location=Location(longitude=116.397029, latitude=39.917839),
        visit_duration=180,
        description="明清皇宫",
        category="历史",
    )
    day = DayPlan(
        date=date_str,
        day_index=0,
        description="故宫一日游",
        transportation="公共交通",
        accommodation="经济型酒店",
        hotel=Hotel(name="北京饭店"),
        attractions=[attraction],
        meals=[
            Meal(type="breakfast", name="早餐"),
            Meal(type="lunch", name="午餐"),
            Meal(type="dinner", name="晚餐"),
        ],
    )
    return TripPlan(
        city="北京",
        start_date=date_str,
        end_date=date_str,
        days=[day],
        weather_info=[],
        overall_suggestions="",
    )


REQUEST = TripRequest(
    city="北京",
    start_date="2026-11-23",
    end_date="2026-11-23",
    travel_days=1,
    transportation="公共交通",
    accommodation="经济型酒店",
    preferences=[],
    free_text_input="",
)


def test_collect_validation_reports_closure_conflict():
    errors, _ = collect_validation(_plan("2026-11-23"), REQUEST, [REF])
    assert any("周一" in error for error in errors), errors


def test_repair_calls_model_when_only_closure_conflict():
    class RecordingComposer:
        def __init__(self):
            self.calls = []
            self.last_usage = {}

        async def compose(self, request, attractions, weather, hotels, feedback,
                          references=None, current=None):
            self.calls.append({"feedback": list(feedback), "current": current})
            return _plan("2026-11-22")

    composer = RecordingComposer()
    nodes = Nodes(toolbox=None, composer=composer, retriever=None)
    state = {
        "request": REQUEST,
        "draft": _plan("2026-11-23"),      # 周一 + 故宫 = 冲突
        "references": [REF],
        "validation_errors": ["故宫博物院 被安排在周一（2026-11-23），但资料显示周一闭馆"],
        "repair_attempts": 0,
    }

    result = asyncio.run(nodes.repair(state))

    assert len(composer.calls) == 1, "只有周一冲突时也必须调模型，不能直接降级"
    assert any("周一" in item for item in composer.calls[0]["feedback"])
    assert result["repair_attempts"] == 1
    assert result["draft"].days[0].date == "2026-11-22"
