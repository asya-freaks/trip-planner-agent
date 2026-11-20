"""rules.py 的单元测试：把 7 条校验规则和 1 条修复闭环钉死。

这些测试刻意不建图、不 mock 模型、不联网——因为规则是纯函数。
运行：cd backend && .venv\\Scripts\\python.exe -m pytest
"""

from datetime import date, timedelta

from app.agent.rules import mechanical_repair, recompute_budget, validate_plan
from app.models.schemas import (
    Attraction,
    Budget,
    DayPlan,
    Hotel,
    Location,
    Meal,
    TripPlan,
    TripRequest,
)

START = date(2026, 11, 21)


# ---------- 构造测试数据的辅助函数（不是 fixture，只是普通函数）----------

def make_request(travel_days: int = 3) -> TripRequest:
    return TripRequest(
        city="北京",
        start_date="2026-11-21",
        end_date="2026-11-23",
        travel_days=travel_days,
        transportation="公共交通",
        accommodation="经济型酒店",
        preferences=[],
        free_text_input="",
    )


def make_attraction(name: str = "故宫博物院", lon: float = 116.397, lat: float = 39.918) -> Attraction:
    return Attraction(
        name=name,
        address="某地址",
        location=Location(longitude=lon, latitude=lat),
        visit_duration=120,
        description="测试用",
        category="景点",
        ticket_price=60,
    )


def make_day(index: int, attractions: list[Attraction], with_dinner: bool = True) -> DayPlan:
    meals = [
        Meal(type="breakfast", name="早餐", estimated_cost=30),
        Meal(type="lunch", name="午餐", estimated_cost=60),
    ]
    if with_dinner:
        meals.append(Meal(type="dinner", name="晚餐", estimated_cost=80))
    return DayPlan(
        date=(START + timedelta(days=index)).isoformat(),
        day_index=index,
        description="测试用",
        transportation="公共交通",
        accommodation="经济型酒店",
        hotel=Hotel(name="北京饭店", estimated_cost=450),
        attractions=attractions,
        meals=meals,
    )


def make_plan(days: list[DayPlan]) -> TripPlan:
    plan = TripPlan(
        city="北京",
        start_date="2026-11-21",
        end_date="2026-11-23",
        days=days,
        weather_info=[],
        overall_suggestions="测试用",
    )
    return plan.model_copy(update={"budget": recompute_budget(plan.days)})


def default_plan() -> TripPlan:
    return make_plan([make_day(i, [make_attraction(f"景点{i}A"), make_attraction(f"景点{i}B")]) for i in range(3)])


# ---------- 8 个测试：一个规则一条 ----------

def test_valid_plan_has_no_errors():
    """基线：合格的计划必须一条错都没有，否则后面 7 个测试都没意义。"""
    assert validate_plan(default_plan(), make_request()) == []


def test_day_count_mismatch_is_caught():
    """天数不符：说 3 天，只给了 2 天。"""
    plan = default_plan().model_copy(update={"days": default_plan().days[:2]})
    errors = validate_plan(plan, make_request())
    assert any("天数不符" in e for e in errors), errors


def test_wrong_date_is_caught():
    """日期错位：第 1 天写成了 11-22。"""
    plan = default_plan()
    days = list(plan.days)
    days[0] = days[0].model_copy(update={"date": "2026-11-22"})
    errors = validate_plan(plan.model_copy(update={"days": days}), make_request())
    assert any("日期错误" in e for e in errors), errors


def test_zero_coordinate_is_caught():
    """坐标越界：模型把坐标填成 0,0 —— 真实 LLM 最常犯的错。"""
    plan = default_plan()
    days = list(plan.days)
    days[0] = days[0].model_copy(
        update={"attractions": [make_attraction("坏坐标景点", lon=0.0, lat=0.0), make_attraction("正常景点")]}
    )
    errors = validate_plan(plan.model_copy(update={"days": days}), make_request())
    assert any("坐标越界" in e for e in errors), errors


def test_duplicate_attraction_is_caught():
    """景点重复：同名景点出现在不同天，说明模型在套模板。"""
    plan = default_plan()
    days = list(plan.days)
    days[1] = days[1].model_copy(update={"attractions": [make_attraction("景点0A")]})
    errors = validate_plan(plan.model_copy(update={"days": days}), make_request())
    assert any("景点重复" in e for e in errors), errors


def test_missing_meal_is_caught():
    """少一餐：只有早午餐，没有晚餐。"""
    plan = make_plan([make_day(i, [make_attraction(f"景点{i}A")], with_dinner=False) for i in range(3)])
    errors = validate_plan(plan, make_request())
    assert any("缺少餐次" in e for e in errors), errors


def test_unbalanced_budget_is_caught():
    """预算不平：各项之和与总数对不上（模型自己加错的典型）。"""
    plan = default_plan()
    budget = plan.budget.model_copy(update={"total": plan.budget.total + 100})
    errors = validate_plan(plan.model_copy(update={"budget": budget}), make_request())
    assert any("预算不平" in e for e in errors), errors


def test_mechanical_repair_then_validate_passes():
    """修复闭环：坏坐标 + 少晚餐 + 预算不平，机械修复之后必须能通过校验。

    这条是"repair → validate"那条边存在的理由，也是 A3 换真实工具后的安全网。
    """
    broken_days = [
        make_day(0, [make_attraction("坏坐标景点", lon=0.0, lat=0.0), make_attraction("正常景点")], with_dinner=False),
        make_day(1, [make_attraction("景点1A")]),
        make_day(2, [make_attraction("景点2A")]),
    ]
    broken = make_plan(broken_days)
    broken = broken.model_copy(
        update={"budget": broken.budget.model_copy(update={"total": broken.budget.total + 100})}
    )

    assert validate_plan(broken, make_request()) != [], "构造的坏数据应当校验失败"

    repaired, notes = mechanical_repair(broken)

    assert notes, "修复过程应留下记录"
    assert validate_plan(repaired, make_request()) == []
    assert repaired.days[0].attractions[0].name == "正常景点"
    assert repaired.budget.total == sum(
        [a.ticket_price for d in repaired.days for a in d.attractions]
        + [m.estimated_cost for d in repaired.days for m in d.meals]
        + [d.hotel.estimated_cost for d in repaired.days]
    )
