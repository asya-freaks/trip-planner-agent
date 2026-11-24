"""SSE 与 Trace 查询的契约测试（mock 模式，不联网、不花钱）。"""

import json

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

    yield TestClient(app)
    runtime_module.reset_runtime()


def test_stream_emits_span_and_final(client):
    with client.stream("POST", "/api/trip/plan/stream", json=PAYLOAD) as response:
        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        body = "".join(response.iter_text())

    assert "event: span_start" in body
    assert "event: span_end" in body
    assert "event: final" in body

    final_data = None
    # sse-starlette 用 \r\n 分行，先统一再切事件块
    for block in body.replace("\r\n", "\n").split("\n\n"):
        if "event: final" in block:
            payload = [line[5:].strip() for line in block.splitlines() if line.startswith("data:")]
            final_data = json.loads("".join(payload))
    assert final_data is not None
    assert final_data["status"] == "ok"
    assert final_data["plan"]["days"]
    assert final_data["trace_id"]


def test_trace_endpoint_returns_spans(client):
    response = client.post("/api/trip/plan", json=PAYLOAD)
    assert response.status_code == 200
    trace_id = response.headers["X-Trace-Id"]

    trace = client.get(f"/api/trip/trace/{trace_id}")
    assert trace.status_code == 200, trace.text
    body = trace.json()
    assert body["trace_id"] == trace_id
    assert body["span_count"] >= 5
    names = {span["name"] for span in body["spans"]}
    assert {"intake", "compose", "validate"} <= names


def test_trace_endpoint_rejects_bad_id(client):
    assert client.get("/api/trip/trace/zzzzzzzz").status_code == 400
    # 路径穿越会被 Starlette 规范化掉，到不了 handler —— 仍然是"被拒绝"
    assert client.get("/api/trip/trace/..%2Fetc%2Fpasswd").status_code in (400, 404)
    assert client.get("/api/trip/trace/deadbeef").status_code == 404
