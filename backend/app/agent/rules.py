"""阶段 1 / A2：纯规则。全部是不依赖图、不依赖网络、不依赖 LLM 的函数。

为什么单独一个文件：
  校验规则最容易写错，也最值得写单测。把它从节点里剥出来，
  测试时就不用建图、不用 mock 模型——直接喂一个 TripPlan 进去。
"""

from datetime import date, timedelta
import re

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


# ---------- 事实审计（防幻觉第 2、3 层）----------

CITATION_RE = re.compile(r"\[(bj-\d{3})\]")

# 只审计"具体到可核对"的断言；"建议提前预约"这种泛化建议不拦
_GROUNDING_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"周[一二三四五六日]\s*(?:全天)?闭馆"), "闭馆日"),
    (re.compile(r"\d{1,2}[:：]\d{2}\s*(?:停止入馆|停止入场|开放|闭馆)"), "开放时刻"),
    (re.compile(r"门票\s*\d+\s*元"), "门票价格"),
    (re.compile(r"提前\s*\d+\s*天"), "提前预约天数"),
)


def plan_prose(plan: TripPlan) -> str:
    """模型生成的全部散文（审计范围）。事实字段（坐标/天气/预算）不在其中。"""

    parts = [plan.overall_suggestions]
    for day in plan.days:
        parts.append(day.description)
        parts.extend(attraction.description for attraction in day.attractions)
    return "\n".join(part for part in parts if part)


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _claim_token(matched: str) -> str:
    """抽出断言里最该被核对的那一小段：时刻 / 数字 / 周几。"""

    for pattern in (r"\d{1,2}[:：]\d{2}", r"\d+", r"周[一二三四五六日]"):
        found = re.search(pattern, matched)
        if found:
            return _compact(found.group())
    return _compact(matched)


def audit_citations(plan: TripPlan, references: list[dict]) -> list[str]:
    """引用了本次没有提供的资料编号 → 阻断级错误（模型在编来源）。"""

    allowed = {ref.get("id") for ref in references}
    cited = set(CITATION_RE.findall(plan_prose(plan)))
    return [f"引用了不存在的资料编号：{cid}" for cid in sorted(cited - allowed) if cid]


def audit_grounding(plan: TripPlan, references: list[dict]) -> list[str]:
    """具体断言必须在参考资料里找到依据，否则告警（不阻断，但要暴露）。"""

    prose = plan_prose(plan)
    corpus = _compact(" ".join(ref.get("text", "") for ref in references))

    warnings: list[str] = []
    for pattern, label in _GROUNDING_RULES:
        for match in pattern.finditer(prose):
            claim = match.group(0)
            if not references:
                warnings.append(f"无参考资料却断言{label}：{claim}")
            elif _claim_token(claim) not in corpus:
                warnings.append(f"{label}断言在资料中找不到依据：{claim}")
    return list(dict.fromkeys(warnings))


def audit_closure_conflicts(plan: TripPlan, references: list[dict]) -> list[str]:
    """逻辑冲突：把"周一闭馆"的景点排在周一 → 阻断级错误。

    这是"极性"唯一能被代码可靠卡住的地方：
    我们判断不了用户问题的语气，但能判断"行程日期 vs 资料约束"是否矛盾。
    """

    closed_on_monday = [
        ref for ref in references
        if "周一" in ref.get("text", "") and "闭馆" in ref.get("text", "")
    ]
    if not closed_on_monday:
        return []

    errors: list[str] = []
    for day in plan.days:
        try:
            weekday = date.fromisoformat(day.date).weekday()
        except ValueError:
            continue
        if weekday != 0:      # 0 = 周一
            continue
        for attraction in day.attractions:
            for ref in closed_on_monday:
                haystack = ref.get("text", "") + ref.get("title", "")
                if attraction.name and attraction.name in haystack:
                    errors.append(
                        f"{attraction.name} 被安排在周一（{day.date}），但资料显示周一闭馆"
                    )
    return list(dict.fromkeys(errors))


def collect_validation(
    plan: TripPlan,
    request: TripRequest,
    references: list[dict] | None = None,
) -> tuple[list[str], list[str]]:
    """一次算全：阻断级错误 + 告警。

    唯一入口。validate 节点和 repair 节点都必须调它——
    以前 repair 只调 validate_plan，导致"引用错误 / 周一闭馆冲突"被漏掉：
    remaining 为空 → 不调模型 → 同样的错再出现 → 白白降级，模型全程不知道自己错在哪。
    """

    refs = references or []
    errors = validate_plan(plan, request)
    errors += audit_citations(plan, refs)
    errors += audit_closure_conflicts(plan, refs)
    warnings = audit_grounding(plan, refs)
    return errors, warnings
