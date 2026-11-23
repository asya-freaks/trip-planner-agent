"""事实审计测试：防幻觉第 2、3 层 + 逻辑冲突的可执行规格。"""

from app.agent.rules import audit_citations, audit_closure_conflicts, audit_grounding
from app.models.schemas import Attraction, DayPlan, Hotel, Location, TripPlan


def _plan(text: str) -> TripPlan:
    day = DayPlan(
        date="2026-11-21",
        day_index=0,
        description=text,
        transportation="公共交通",
        accommodation="经济型酒店",
        hotel=Hotel(name="某酒店"),
        attractions=[],
        meals=[],
    )
    return TripPlan(
        city="北京",
        start_date="2026-11-21",
        end_date="2026-11-21",
        days=[day],
        weather_info=[],
        overall_suggestions=text,
    )


def _plan_on(date_str: str, attraction_name: str) -> TripPlan:
    day = DayPlan(
        date=date_str,
        day_index=0,
        description="",
        transportation="公共交通",
        accommodation="经济型酒店",
        hotel=Hotel(name="某酒店"),
        attractions=[
            Attraction(
                name=attraction_name,
                address="某地址",
                location=Location(longitude=116.397, latitude=39.918),
                visit_duration=180,
                description="",
                category="历史",
            )
        ],
        meals=[],
    )
    return TripPlan(
        city="北京",
        start_date=date_str,
        end_date=date_str,
        days=[day],
        weather_info=[],
        overall_suggestions="",
    )


REFS = [
    {
        "id": "bj-001",
        "title": "故宫周一闭馆",
        "text": "故宫博物院除法定节假日外，周一全天闭馆。旺季 8:30-17:00，16:00 停止入场。",
        "score": 0.75,
        "source": "官方公告 / 核对于2026-11",
    }
]


def test_unknown_citation_is_blocking():
    errors = audit_citations(_plan("建议提前预约[bj-999]。"), REFS)
    assert errors == ["引用了不存在的资料编号：bj-999"]


def test_known_citation_passes():
    assert audit_citations(_plan("周一闭馆[bj-001]。"), REFS) == []


def test_grounded_claim_has_no_warning():
    warnings = audit_grounding(_plan("故宫周一闭馆，16:00 停止入场[bj-001]。"), REFS)
    assert warnings == []


def test_claim_without_references_warns():
    warnings = audit_grounding(_plan("故宫周一闭馆，16:00 停止入场。"), [])
    assert len(warnings) == 2
    assert all("无参考资料" in warning for warning in warnings)


def test_claim_not_in_references_warns():
    references = [dict(REFS[0], text="香山红叶季在十月下旬。")]
    warnings = audit_grounding(_plan("故宫 16:00 停止入场。"), references)
    assert any("找不到依据" in warning for warning in warnings)


def test_monday_closure_conflict_is_blocking():
    errors = audit_closure_conflicts(_plan_on("2026-11-23", "故宫博物院"), REFS)
    assert errors == ["故宫博物院 被安排在周一（2026-11-23），但资料显示周一闭馆"]


def test_sunday_has_no_closure_conflict():
    assert audit_closure_conflicts(_plan_on("2026-11-22", "故宫博物院"), REFS) == []
