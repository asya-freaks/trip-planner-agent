"""Trace 的单元测试：span 树、失败标记、JSONL 落盘。"""

import json

import pytest

from app.agent.trace import current_tracer, flush_trace, reset_trace, start_trace


@pytest.fixture(autouse=True)
def _clean():
    reset_trace()
    yield
    reset_trace()


def test_span_tree_has_parent_link(tmp_path):
    tracer = start_trace("t-test")
    with tracer.span("node_a", "node"):
        with tracer.span("tool.x", "tool"):
            pass

    assert len(tracer.spans) == 2
    tool, node = tracer.spans          # 内层先结束，先入列表
    assert node["name"] == "node_a"
    assert tool["parent_id"] == node["span_id"]
    assert node["parent_id"] is None

    path = tracer.flush(tmp_path)
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert all(line["trace_id"] == "t-test" for line in lines)


def test_failed_span_is_marked():
    tracer = start_trace("t-fail")
    with pytest.raises(ValueError):
        with tracer.span("boom", "node"):
            raise ValueError("炸了")

    assert tracer.spans[0]["ok"] is False
    assert "ValueError" in tracer.spans[0]["error"]


def test_tokens_roll_up():
    tracer = start_trace("t-token")
    with tracer.span("compose", "node") as span:
        span["attrs"]["tokens"] = {"total_tokens": 1234}
    assert tracer.total_tokens() == 1234


def test_flush_without_tracer_returns_none():
    assert flush_trace() is None
    assert current_tracer() is None
