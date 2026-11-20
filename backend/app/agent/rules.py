"""阶段 1 / A2：纯规则。全部是不依赖图、不依赖网络、不依赖 LLM 的函数。

为什么单独一个文件：
  校验规则最容易写错，也最值得写单测。把它从节点里剥出来，
  测试时就不用建图、不用 mock 模型——直接喂一个 TripPlan 进去。
"""

from datetime import date, timedelta

from ..models.schemas import Budget, DayPlan, Meal, TripPlan, TripRequest

# 中国陆地大致经纬度范围，用来抓"0,0"或北纬南纬写反这类错误
LON_MIN, LAT_MIN, LON_MAX, LAT_MAX = 73.0, 3.0, 135.0, 54.0

MEAL_TYPES = ("breakfast", "lunch", "dinner")


def in_china(longitude: float, latitude: float) -> bool:
    return LON_MIN <= longitude <= LON_MAX and LAT_MIN <= latitude <= LAT_MAX


def recompute_budget(days: list[DayPlan]) -> Budget:
    """预算只能由代码算，不许由模型编。"""

    attractions = sum(a.ticket_price for d in days for a in d.attractions)
    meals = sum(m.estimated_cost for d in days for m in d.meals)
    hotels = sum((d.hotel.estimated_cost if d.hotel else 0) for d in days)
    transport = 0
    return Budget(
        total_attractions=attractions,
        total_hotels=hotels,
        total_meals=meals,
        total_transportation=transport,
        total=attractions + hotels + meals + transport,
    )


def validate_plan(plan: TripPlan, request: TripRequest) -> list[str]:
    """返回错误清单；空列表 = 通过。这里只判断"对不对"，不判断"好不好"。"""

    errors: list[str] = []

    if len(plan.days) != request.travel_days:
        errors.append(f"天数不符：期望 {request.travel_days}，实际 {len(plan.days)}")

    try:
        start = date.fromisoformat(request.start_date)
    except ValueError:
        start = None
        errors.append(f"开始日期格式非法：{request.start_date}")

    seen: set[str] = set()
    for index, day in enumerate(plan.days):
        if start and day.date != (start + timedelta(days=index)).isoformat():
            errors.append(f"第{index + 1}天日期错误：{day.date}")

        if not day.attractions:
            errors.append(f"第{index + 1}天没有景点")

        for attraction in day.attractions:
            lon, lat = attraction.location.longitude, attraction.location.latitude
            if not in_china(lon, lat):
                errors.append(f"坐标越界：{attraction.name}({lon},{lat})")
            if attraction.name in seen:
                errors.append(f"景点重复：{attraction.name}")
            seen.add(attraction.name)

        kinds = {meal.type for meal in day.meals}
        missing = set(MEAL_TYPES) - kinds
        if missing:
            errors.append(f"第{index + 1}天缺少餐次：{sorted(missing)}")

        if day.hotel is None:
            errors.append(f"第{index + 1}天没有酒店")

    if plan.budget is None:
        errors.append("缺少预算")
    else:
        parts = (
            plan.budget.total_attractions
            + plan.budget.total_hotels
            + plan.budget.total_meals
            + plan.budget.total_transportation
        )
        if parts != plan.budget.total:
            errors.append(f"预算不平：分项合计 {parts} != 总计 {plan.budget.total}")

    return errors


def mechanical_repair(plan: TripPlan) -> tuple[TripPlan, list[str]]:
    """只做"能算出来的修复"：丢坏数据、补默认值、重算预算。

    改不动的问题（比如某天一个景点都没有）留给条件边去降级，
    不要在这里偷偷编景点。
    """

    notes: list[str] = []
    seen: set[str] = set()
    repaired_days: list[DayPlan] = []

    for index, day in enumerate(plan.days):
        kept = []
        for attraction in day.attractions:
            lon, lat = attraction.location.longitude, attraction.location.latitude
            if not in_china(lon, lat):
                notes.append(f"丢弃坐标无效的景点：{attraction.name}")
                continue
            if attraction.name in seen:
                notes.append(f"丢弃重复景点：{attraction.name}")
                continue
            seen.add(attraction.name)
            kept.append(attraction)

        meals = list(day.meals)
        have = {meal.type for meal in meals}
        for kind, label in zip(MEAL_TYPES, ("早餐", "午餐", "晚餐")):
            if kind not in have:
                meals.append(
                    Meal(type=kind, name=f"{label}（自由安排）", description="未安排", estimated_cost=0)
                )
                notes.append(f"第{index + 1}天补默认{label}")

        repaired_days.append(day.model_copy(update={"attractions": kept, "meals": meals}))

    repaired = plan.model_copy(update={"days": repaired_days})
    repaired = repaired.model_copy(update={"budget": recompute_budget(repaired_days)})
    return repaired, notes
