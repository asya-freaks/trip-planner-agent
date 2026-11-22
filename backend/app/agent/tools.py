"""阶段 1 / A2：工具层与生成层（可替换的依赖）。

A2 全部是 Mock：不联网、不花钱、结果确定，用来验证"图的结构"。
A3 会新增 AmapToolbox（走 MCP）与 LlmComposer（走 function calling），
只要它们实现同样的三个方法，图一行都不用改——这就是"变化被关在盒子里"。
"""

import asyncio
from datetime import date, timedelta

from ..models.schemas import (
    Attraction,
    DayPlan,
    Hotel,
    Location,
    Meal,
    TripPlan,
    TripRequest,
    WeatherInfo,
)
from .rules import recompute_budget
from .state import PoiCandidate


class MockToolbox:
    """假的"高德工具"：字段形状照着 spike 05 的真实返回做。"""

    def __init__(self, scenario: str = "happy") -> None:
        self.scenario = scenario

    async def search_pois(self, request: TripRequest) -> list[PoiCandidate]:
        await asyncio.sleep(0.05)
        if self.scenario == "degraded":
            return []

        pois = [
            PoiCandidate(poi_id="B000A8UIN8", name="故宫博物院", address="景山前街4号",
                         typecode="110201", longitude=116.397029, latitude=39.917839,
                         rating=4.9, opentime="08:30-17:00", level="AAAAA"),
            PoiCandidate(poi_id="B000A9PIYM", name="天坛公园", address="天坛路甲1号",
                         typecode="110201", longitude=116.406, latitude=39.882,
                         rating=4.7, opentime="06:00-22:00", level="AAAAA"),
            PoiCandidate(poi_id="B000A8UIN9", name="颐和园", address="新建宫门路19号",
                         typecode="110201", longitude=116.275, latitude=39.999,
                         rating=4.8, opentime="06:30-18:00", level="AAAAA"),
            PoiCandidate(poi_id="B000A8UINA", name="中国国家博物馆", address="东长安街16号",
                         typecode="140100", longitude=116.401, latitude=39.905,
                         rating=4.8, opentime="09:00-17:00", level="AAAAA"),
            PoiCandidate(poi_id="B000A8UINB", name="景山公园", address="景山西街44号",
                         typecode="110201", longitude=116.396, latitude=39.925,
                         rating=4.6, opentime="06:00-21:00", level="AAAA"),
            PoiCandidate(poi_id="B000A8UINC", name="什刹海", address="羊房胡同23号",
                         typecode="110201", longitude=116.386, latitude=39.940,
                         rating=4.5, opentime="全天", level="AAAA"),
        ]

        if self.scenario == "repair":
            # 模拟模型把坐标填成 0,0（真实 LLM 的常见毛病），交给 validate 抓出来
            pois[0] = pois[0].model_copy(update={"longitude": None, "latitude": None})

        return pois

    async def fetch_weather(self, request: TripRequest) -> list[WeatherInfo]:
        await asyncio.sleep(0.05)
        if self.scenario == "degraded":
            raise TimeoutError("mock: 天气服务超时")

        start = date.fromisoformat(request.start_date)
        # 真实高德只给 4 天预报，这里照抄这个限制
        return [
            WeatherInfo(
                date=(start + timedelta(days=i)).isoformat(),
                day_weather="晴",
                night_weather="多云",
                day_temp=8 - i,
                night_temp=-2 - i,
                wind_direction="西北",
                wind_power="1-3级",
            )
            for i in range(min(request.travel_days, 4))
        ]

    async def search_hotels(self, request: TripRequest) -> list[PoiCandidate]:
        await asyncio.sleep(0.05)
        if self.scenario == "degraded":
            return []
        return [
            PoiCandidate(poi_id="H001", name="北京饭店", address="东长安街33号",
                         typecode="100000", longitude=116.407, latitude=39.909, rating=4.7),
            PoiCandidate(poi_id="H002", name="王府井大酒店", address="王府井大街57号",
                         typecode="100000", longitude=116.411, latitude=39.914, rating=4.5),
            PoiCandidate(poi_id="H003", name="前门客栈", address="前门大街18号",
                         typecode="100000", longitude=116.397, latitude=39.897, rating=4.3),
        ]


class MockComposer:
    """假的"LLM 生成"：按确定规则把候选 POI 排成行程，用来验证数据流。

    刻意不做的事：不编造候选列表以外的景点；预算用代码算。
    """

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
        await asyncio.sleep(0.05)
        start = date.fromisoformat(request.start_date)
        days: list[DayPlan] = []

        for index in range(request.travel_days):
            picks = attractions[index * 2 : (index + 1) * 2]
            day_attractions = [
                Attraction(
                    name=poi.name,
                    address=poi.address,
                    location=Location(
                        longitude=poi.longitude if poi.longitude is not None else 0.0,
                        latitude=poi.latitude if poi.latitude is not None else 0.0,
                    ),
                    visit_duration=120,
                    description=f"{poi.name}（mock 文案）",
                    category="景点",
                    rating=poi.rating,
                    poi_id=poi.poi_id,
                    ticket_price=60,
                )
                for poi in picks
            ]

            hotel_poi = hotels[min(index, len(hotels) - 1)] if hotels else None
            hotel = (
                Hotel(
                    name=hotel_poi.name,
                    address=hotel_poi.address,
                    location=Location(
                        longitude=hotel_poi.longitude or 0.0,
                        latitude=hotel_poi.latitude or 0.0,
                    ),
                    price_range="400-600元",
                    rating=str(hotel_poi.rating or ""),
                    distance="距市中心约2公里",
                    type="经济型酒店",
                    estimated_cost=450,
                )
                if hotel_poi
                else None
            )

            days.append(
                DayPlan(
                    date=(start + timedelta(days=index)).isoformat(),
                    day_index=index,
                    description=f"第{index + 1}天：{request.city}经典路线",
                    transportation=request.transportation,
                    accommodation=request.accommodation,
                    hotel=hotel,
                    attractions=day_attractions,
                    meals=[
                        Meal(type="breakfast", name="酒店早餐", estimated_cost=30),
                        Meal(type="lunch", name="当地午餐", estimated_cost=60),
                        Meal(type="dinner", name="当地晚餐", estimated_cost=80),
                    ],
                )
            )

        plan = TripPlan(
            city=request.city,
            start_date=request.start_date,
            end_date=request.end_date,
            days=days,
            weather_info=weather,
            overall_suggestions="mock 生成的行程，仅用于验证图结构。",
            budget=None,
        )
        return plan.model_copy(update={"budget": recompute_budget(days)})
