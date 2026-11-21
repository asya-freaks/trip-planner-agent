"""离线工具箱：形状与 AmapToolbox 一致，读夹具、不联网。

用途：
  * 契约回归（网络再烂也能跑）
  * 演示与面试（数据确定，可复现）

数据来自 spikes/fixtures/beijing.json（真实高德返回的抓取）。
"""

import json
from pathlib import Path

from ..models.schemas import TripRequest, WeatherInfo
from .state import PoiCandidate


class FixtureToolbox:
    def __init__(self, path: Path) -> None:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.pois = [PoiCandidate(**item) for item in data["pois"]]
        self.hotels = [PoiCandidate(**item) for item in data["hotels"]]
        self.weather = [WeatherInfo(**item) for item in data["weather"]]

    async def search_pois(self, request: TripRequest) -> list[PoiCandidate]:
        return self.pois

    async def fetch_weather(self, request: TripRequest) -> list[WeatherInfo]:
        return [w for w in self.weather if request.start_date <= w.date <= request.end_date]

    async def search_hotels(self, request: TripRequest) -> list[PoiCandidate]:
        return self.hotels
