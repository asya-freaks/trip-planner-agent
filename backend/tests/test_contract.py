"""阶段 1 契约回归：内部换成 LangGraph，对外 JSON 结构必须一字不差。

用 AGENT_BACKEND=mock（假工具 + 假生成器）：
  * 不联网、不花钱、结果确定
  * 验证的是"路由 + 响应模型 + 序列化"，不是模型质量

运行：cd backend && .venv\\Scripts\\python.exe -m pytest
"""

import pytest
from fastapi.testclient import TestClient

PAYLOAD = {
    "city": "北京",
    "start_date": "2026-11-21",
    "end_date": "2026-11-23",
    "travel_days": 3,
    "transportation": "公共交通",
    "accommodation": "经济型酒店",
    "preferences": ["历史文化"],
    "free_text_input": "",
}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("AGENT_BACKEND", "mock")

    from app.agent import runtime as runtime_module

    runtime_module.reset_runtime()

    from app.api.main import app

    # 不用 with：这样不会触发 lifespan（避免依赖 .env 的启动校验）
    yield TestClient(app)

    runtime_module.reset_runtime()


def test_plan_response_contract(client):
    response = client.post("/api/trip/plan", json=PAYLOAD)
    assert response.status_code == 200, response.text

    body = response.json()
    assert body["success"] is True
    assert isinstance(body["message"], str)
    assert response.headers.get("X-Trace-Id")

    data = body["data"]
    assert data["city"] == "北京"
    assert data["start_date"] == "2026-11-21"
    assert data["end_date"] == "2026-11-23"
    assert len(data["days"]) == 3

    day = data["days"][0]
    assert day["date"] == "2026-11-21"
    assert day["day_index"] == 0
    assert len(day["attractions"]) >= 1

    # 前端地图打点依赖的两个字段
    location = day["attractions"][0]["location"]
    assert isinstance(location["longitude"], float)
    assert isinstance(location["latitude"], float)

    # 前端三餐展示依赖的字段
    meal_types = {meal["type"] for meal in day["meals"]}
    assert {"breakfast", "lunch", "dinner"} <= meal_types

    # 前端酒店卡片依赖的字段
    assert day["hotel"]["name"]

    # 预算必须自洽
    budget = data["budget"]
    assert budget is not None
    parts = (
        budget["total_attractions"]
        + budget["total_hotels"]
        + budget["total_meals"]
        + budget["total_transportation"]
    )
    assert budget["total"] == parts

    assert isinstance(data["weather_info"], list)


def test_health_does_not_start_mcp(client):
    response = client.get("/api/trip/health")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "healthy"
    assert body["backend"] == "mock"
    assert body["initialized"] is False  # 健康检查不该有副作用


def test_invalid_request_is_422(client):
    bad = dict(PAYLOAD)
    bad["travel_days"] = 0
    response = client.post("/api/trip/plan", json=bad)
    assert response.status_code == 422
