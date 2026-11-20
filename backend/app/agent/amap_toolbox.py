"""高德工具箱：把 MCP 的原始返回，变成"可用候选"。

只做三件事：
  search_pois   : 关键词搜索 → 过滤（typecode / 子景点）→ top-K → 并发补详情 → PoiCandidate
  fetch_weather : 天气 → 按行程日期过滤 → WeatherInfo
  search_hotels : 搜酒店 → 过滤 → top-K → 补详情（酒店也需要坐标）

刻意不做的事：
  * 不决定"选哪个景点"（那是 compose 的事）
  * 不编造门票价/房价（高德不提供）
  * 不为单条详情失败中断整体（该条坐标留空，交给 rules.validate 统一处理）
"""

import asyncio
import json
from datetime import date, timedelta

from ..models.schemas import TripRequest, WeatherInfo
from .mcp_client import AmapMcpSession, ToolCallError
from .state import PoiCandidate

# 子景点 / 配套设施的名称特征：出现即丢弃
SUB_POI_KEYWORDS = ("检票", "入口", "出口", "停车场", "寄存", "售票", "服务中心", "商店", "厕所", "餐厅")

# 风景名胜 / 博物馆（高德 typecode 前四位）
ATTRACTION_PREFIXES = ("1102", "1100", "1401", "1400")
# 住宿服务
HOTEL_PREFIXES = ("1000",)


class AmapToolbox:
    def __init__(
        self,
        session: AmapMcpSession,
        poi_top_k: int = 8,
        hotel_top_k: int = 4,
        detail_concurrency: int = 6,
    ) -> None:
        self.session = session
        self.poi_top_k = poi_top_k
        self.hotel_top_k = hotel_top_k
        self.detail_concurrency = detail_concurrency

    # ---------- 对外三个方法（和 MockToolbox 签名一致）----------
    async def search_pois(self, request: TripRequest) -> list[PoiCandidate]:
        keywords = self._keywords(request)
        raw: list[PoiCandidate] = []
        for keyword in keywords:
            text = await self.session.call_tool(
                "maps_text_search",
                {"keywords": keyword, "city": request.city, "citylimit": "true"},
            )
            raw.extend(self._parse_search(text))

        candidates = self._dedupe_by_id(raw)
        candidates = [c for c in candidates if self._typecode_ok(c.typecode, ATTRACTION_PREFIXES)]
        candidates = self._drop_sub_pois(candidates)
        return await self._enrich(candidates[: self.poi_top_k])

    async def fetch_weather(self, request: TripRequest) -> list[WeatherInfo]:
        text = await self.session.call_tool("maps_weather", {"city": request.city})
        data = json.loads(text)

        start = date.fromisoformat(request.start_date)
        wanted = {(start + timedelta(days=i)).isoformat() for i in range(request.travel_days)}

        weather: list[WeatherInfo] = []
        for forecast in data.get("forecasts", []):
            if forecast.get("date") not in wanted:
                continue
            weather.append(
                WeatherInfo(
                    date=forecast["date"],
                    day_weather=forecast.get("dayweather", ""),
                    night_weather=forecast.get("nightweather", ""),
                    day_temp=forecast.get("daytemp", 0),
                    night_temp=forecast.get("nighttemp", 0),
                    wind_direction=forecast.get("daywind", ""),
                    wind_power=forecast.get("daypower", ""),
                )
            )
        return weather

    async def search_hotels(self, request: TripRequest) -> list[PoiCandidate]:
        text = await self.session.call_tool(
            "maps_text_search",
            {"keywords": "酒店", "city": request.city, "citylimit": "true"},
        )
        candidates = self._parse_search(text)
        candidates = [c for c in candidates if self._typecode_ok(c.typecode, HOTEL_PREFIXES)]
        return await self._enrich(candidates[: self.hotel_top_k])

    # ---------- 解析 ----------
    @staticmethod
    def _parse_search(text: str) -> list[PoiCandidate]:
        data = json.loads(text)
        result: list[PoiCandidate] = []
        for item in data.get("pois", []):
            poi_id = item.get("id")
            name = item.get("name")
            if not poi_id or not name:
                continue
            longitude, latitude = _split_location(item.get("location"))
            result.append(
                PoiCandidate(
                    poi_id=poi_id,
                    name=name,
                    address=item.get("address", "") or "",
                    typecode=item.get("typecode", "") or "",
                    longitude=longitude,
                    latitude=latitude,
                )
            )
        return result

    @staticmethod
    def _detail_fields(data: dict) -> dict:
        longitude, latitude = _split_location(data.get("location"))
        rating = data.get("rating")
        try:
            rating_value = float(rating) if rating not in (None, "", []) else None
        except (TypeError, ValueError):
            rating_value = None
        return {
            "address": data.get("address") or None,
            "longitude": longitude,
            "latitude": latitude,
            "rating": rating_value,
            "opentime": data.get("opentime2") or None,
            "level": data.get("level") or None,
        }

    # ---------- 过滤 ----------
    @staticmethod
    def _keywords(request: TripRequest) -> list[str]:
        """只搜一次"景点"。

        实测（spikes/09）：单次 text_search 约 4s，多搜一个偏好词等于多花 4s；
        而"历史文化"这类偏好交给 compose 在候选里排序更准、更便宜。
        """

        return ["景点"]

    @staticmethod
    def _dedupe_by_id(candidates: list[PoiCandidate]) -> list[PoiCandidate]:
        seen: set[str] = set()
        unique: list[PoiCandidate] = []
        for candidate in candidates:
            if candidate.poi_id in seen:
                continue
            seen.add(candidate.poi_id)
            unique.append(candidate)
        return unique

    @staticmethod
    def _typecode_ok(typecode: str, prefixes: tuple[str, ...]) -> bool:
        if not typecode:
            return True  # 没给类型的先留着，别误杀
        return any(part.startswith(prefixes) for part in typecode.split("|"))

    @staticmethod
    def _drop_sub_pois(candidates: list[PoiCandidate]) -> list[PoiCandidate]:
        """丢掉"故宫博物院-午门""故宫检票处"这类子点位。

        两条规则：
          1. 名称里出现检票/入口/停车场等设施词 → 丢
          2. 名称是另一个候选的"前缀 + -xxx" → 丢（保留短的那个）
        """

        names = [c.name for c in candidates]
        kept: list[PoiCandidate] = []
        for candidate in candidates:
            if any(word in candidate.name for word in SUB_POI_KEYWORDS):
                continue
            if any(
                other != candidate.name and candidate.name.startswith(other + "-")
                for other in names
            ):
                continue
            kept.append(candidate)
        return kept

    # ---------- 补全 ----------
    async def _enrich(self, candidates: list[PoiCandidate]) -> list[PoiCandidate]:
        # 实测（spikes/09）：服务端串行处理请求，gather 目前拿不到加速（0.92x）。
        # 保留它是因为：① 写法本身正确；② 服务端将来支持并发时自动受益。
        semaphore = asyncio.Semaphore(self.detail_concurrency)

        async def one(candidate: PoiCandidate) -> PoiCandidate:
            async with semaphore:
                try:
                    text = await self.session.call_tool(
                        "maps_search_detail", {"id": candidate.poi_id}
                    )
                except ToolCallError:
                    # 单条详情失败：保留候选，坐标留空，交给 validate 决策
                    return candidate
                fields = {k: v for k, v in self._detail_fields(json.loads(text)).items() if v is not None}
                return candidate.model_copy(update=fields)

        return list(await asyncio.gather(*(one(c) for c in candidates)))


def _split_location(value) -> tuple[float | None, float | None]:
    """高德把坐标塞在一个字符串里："116.397029,39.917839"。"""

    if not isinstance(value, str) or "," not in value:
        return None, None
    longitude_text, latitude_text = value.split(",", 1)
    try:
        return float(longitude_text), float(latitude_text)
    except ValueError:
        return None, None
