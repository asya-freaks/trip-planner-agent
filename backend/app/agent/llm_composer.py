"""阶段 1 / A3：用真实 LLM 生成行程（function calling）。

5 条硬规则（全部来自 spikes/11、12 的实测）：
  1. 强制填表 + 只信结构，不信内容：with_structured_output 保"有对象"，validate 保"不是空壳"
  2. 坐标回填：按景点名查候选，用候选坐标覆盖模型给的值（模型会照抄 0,0）
  3. 候选白名单：模型编出来的景点直接丢弃（不在候选里的不许进行程）
  4. 天气注入：weather_info 用真实天气覆盖，不让模型生成
  5. 距离计算：hotel.distance 用 haversine 算，不用模型编的字符串

价格只作"估算"：ticket_price / estimated_cost 保留模型估值，字段名本身就是估算语义，
任何对外文案都不得声称"真实价格"（高德不提供这两个字段）。
"""

import math

from langchain_openai import ChatOpenAI

from ..models.schemas import DayPlan, Location, TripPlan, TripRequest, WeatherInfo
from .prompts import COMPOSE_SYSTEM, COMPOSE_USER_TEMPLATE, REPAIR_TEMPLATE
from .rules import recompute_budget
from .state import PoiCandidate


class ComposerError(RuntimeError):
    """生成失败：模型没按 schema 返回，或返回后无法解析。"""


class LlmComposer:
    def __init__(self, llm: ChatOpenAI, temperature: float = 0.3) -> None:
        self.llm = llm
        self.temperature = temperature
        self._structured = llm.with_structured_output(
            TripPlan, method="function_calling", include_raw=True
        )
        # 供上层（trace / 阶段3 token 统计）读取
        self.last_usage: dict[str, int] = {}
        self.last_stats: dict[str, int] = {}
        self.last_prompt: str = ""

    # ---------- 对外 ----------
    async def compose(
        self,
        request: TripRequest,
        attractions: list[PoiCandidate],
        weather: list[WeatherInfo],
        hotels: list[PoiCandidate],
        feedback: list[str],
        references: list[dict] | None = None,
        current: TripPlan | None = None,
    ) -> TripPlan:
        """feedback 非空 = 修复模式；current 是上一版，用来让模型"只改问题，别重写"。"""

        prompt = self._build_prompt(request, attractions, weather, hotels, feedback, references, current)
        self.last_prompt = prompt  # 排障用：修复时能看到到底喂了什么

        try:
            result = await self._structured.ainvoke(prompt)
        except Exception as exc:
            raise ComposerError(f"模型调用失败：{type(exc).__name__}: {exc}") from exc

        if result.get("parsing_error") is not None:
            raise ComposerError(f"结构化解析失败：{result['parsing_error']}")

        draft: TripPlan = result["parsed"]
        self.last_usage = self._read_usage(result.get("raw"))

        return self._enforce_facts(draft, request, attractions, weather, hotels)

    # ---------- 提示词 ----------
    def _build_prompt(
        self,
        request: TripRequest,
        attractions: list[PoiCandidate],
        weather: list[WeatherInfo],
        hotels: list[PoiCandidate],
        feedback: list[str],
        references: list[dict] | None = None,
        current: TripPlan | None = None,
    ) -> str:
        prompt = COMPOSE_USER_TEMPLATE.format(
            city=request.city,
            travel_days=request.travel_days,
            start_date=request.start_date,
            end_date=request.end_date,
            transportation=request.transportation,
            accommodation=request.accommodation,
            preferences="、".join(request.preferences) or "无",
            free_text=request.free_text_input or "无",
            poi_candidates=self._format_pois(attractions),
            hotel_candidates=self._format_pois(hotels),
            weather=self._format_weather(weather),
            references=self._format_references(references),
        )
        if feedback:
            prompt += "\n" + REPAIR_TEMPLATE.format(
                validation_errors="\n".join(f"- {e}" for e in feedback)
            )
            if current is not None:
                prompt += "\n当前版本（只修正上面的问题，其余保持不变，不要重写文案）：\n"
                prompt += self._format_plan_digest(current)
        return COMPOSE_SYSTEM + "\n\n" + prompt

    @staticmethod
    def _format_references(references: list[dict] | None) -> str:
        """把检索结果拼成带编号的参考资料；没有就明确告诉模型"别编"。"""

        if not references:
            return "（本次没有检索到相关资料。不要编造开放时间、预约政策、票价等具体信息。）"
        blocks = []
        for ref in references:
            blocks.append(
                f"[{ref['id']}] {ref['title']}（相关性 {ref['score']}，来源 {ref['source']}）\n{ref['text']}"
            )
        return "\n\n".join(blocks)

    @staticmethod
    def _format_plan_digest(plan: TripPlan) -> str:
        """只给"每天有什么"，不给描述文案——修复不需要 2000 token 的上下文。"""

        lines = []
        for day in plan.days:
            names = "、".join(a.name for a in day.attractions) or "无"
            hotel = day.hotel.name if day.hotel else "无"
            meals = "、".join(sorted(m.type for m in day.meals)) or "无"
            lines.append(
                f"- {day.date}（day_index={day.day_index}）景点：{names}；酒店：{hotel}；餐次：{meals}"
            )
        return "\n".join(lines)

    @staticmethod
    def _format_pois(items: list[PoiCandidate]) -> str:
        if not items:
            return "（无候选，请把对应数组留空）"
        return "\n".join(
            f"- {p.name} | {p.address} | 评分={p.rating} | 坐标={p.longitude},{p.latitude} | id={p.poi_id}"
            for p in items
        )

    @staticmethod
    def _format_weather(items: list[WeatherInfo]) -> str:
        if not items:
            return "（无天气数据）"
        return "\n".join(
            f"- {w.date} {w.day_weather}/{w.night_weather} {w.day_temp}~{w.night_temp}°C"
            for w in items
        )

    # ---------- 事实回填（规则 2/3/4/5）----------
    def _enforce_facts(
        self,
        draft: TripPlan,
        request: TripRequest,
        attractions: list[PoiCandidate],
        weather: list[WeatherInfo],
        hotels: list[PoiCandidate],
    ) -> TripPlan:
        by_name = {p.name: p for p in attractions}
        hotel_by_name = {h.name: h for h in hotels}
        stats = {"coords_fixed": 0, "dropped": 0, "hotel_coords_fixed": 0, "distance_computed": 0}

        days: list[DayPlan] = []
        for day in draft.days:
            kept = []
            for attraction in day.attractions:
                candidate = by_name.get(attraction.name)
                if candidate is None:
                    stats["dropped"] += 1
                    continue
                if candidate.longitude is None or candidate.latitude is None:
                    kept.append(attraction)
                    continue
                location = Location(longitude=candidate.longitude, latitude=candidate.latitude)
                if (attraction.location.longitude, attraction.location.latitude) != (
                    location.longitude,
                    location.latitude,
                ):
                    stats["coords_fixed"] += 1
                kept.append(
                    attraction.model_copy(
                        update={
                            "location": location,
                            "poi_id": candidate.poi_id,
                            "address": attraction.address or candidate.address,
                            "rating": attraction.rating if attraction.rating is not None else candidate.rating,
                        }
                    )
                )

            hotel = day.hotel
            if hotel is not None:
                candidate = hotel_by_name.get(hotel.name)
                if candidate is None:
                    # 不在候选里的酒店：保留名字，但清掉坐标，避免前端在地图上打一个假点
                    hotel = hotel.model_copy(update={"location": None, "distance": ""})
                else:
                    if candidate.longitude is not None and candidate.latitude is not None:
                        hotel_location = Location(
                            longitude=candidate.longitude, latitude=candidate.latitude
                        )
                        if hotel.location != hotel_location:
                            stats["hotel_coords_fixed"] += 1
                        hotel = hotel.model_copy(update={"location": hotel_location})
                    if kept and hotel.location is not None:
                        anchor = kept[0].location
                        km = haversine_km(hotel.location, anchor)
                        hotel = hotel.model_copy(update={"distance": f"距{kept[0].name}约{km:.1f}公里"})
                        stats["distance_computed"] += 1

            days.append(day.model_copy(update={"attractions": kept, "hotel": hotel}))

        self.last_stats = stats
        plan = draft.model_copy(
            update={
                "city": request.city,
                "start_date": request.start_date,
                "end_date": request.end_date,
                "days": days,
                "weather_info": weather,          # 规则4：天气只信工具
            }
        )
        budget = recompute_budget(days)
        if budget.total == 0:
            # 全 0 说明模型一个价格都没给：宁可不显示预算，也不要展示一个假的"¥0"
            budget = None
        return plan.model_copy(update={"budget": budget})

    # ---------- token ----------
    @staticmethod
    def _read_usage(raw) -> dict[str, int]:
        meta = getattr(raw, "usage_metadata", None) or {}
        return {
            "prompt_tokens": int(meta.get("input_tokens") or 0),
            "completion_tokens": int(meta.get("output_tokens") or 0),
            "total_tokens": int(meta.get("total_tokens") or 0),
        }


def haversine_km(a: Location, b: Location) -> float:
    """两点球面距离（公里）。纯函数，不依赖任何服务。"""

    radius = 6371.0
    lat1, lon1, lat2, lon2 = map(math.radians, (a.latitude, a.longitude, b.latitude, b.longitude))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(h))
