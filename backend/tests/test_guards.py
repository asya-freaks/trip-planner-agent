"""三道闸的单元测试（不建图、不联网）。"""

import time

import pytest

from app.agent.guards import (
    BudgetExceeded,
    ToolCallRejected,
    add_tokens,
    check_deadline,
    current_budget,
    register_tool,
    reset_budget,
    start_budget,
)


@pytest.fixture(autouse=True)
def _clean():
    reset_budget()
    yield
    reset_budget()


def test_duplicate_tool_call_is_rejected():
    start_budget(max_tools=5)
    register_tool("search_pois", {"city": "北京"})
    with pytest.raises(ToolCallRejected, match="重复调用"):
        register_tool("search_pois", {"city": "北京"})


def test_same_tool_different_args_is_allowed():
    start_budget(max_tools=5)
    register_tool("search_pois", {"city": "北京"})
    register_tool("search_pois", {"city": "上海"})   # 参数不同，不算重复
    assert current_budget().tools_used == 2


def test_total_tool_calls_limited():
    start_budget(max_tools=2)
    register_tool("a", {})
    register_tool("b", {})
    with pytest.raises(ToolCallRejected, match="超限"):
        register_tool("c", {})


def test_token_budget():
    start_budget(max_tokens=100)
    add_tokens({"total_tokens": 60})
    with pytest.raises(BudgetExceeded, match="token 超限"):
        add_tokens({"total_tokens": 60})


def test_deadline():
    # 不要用 sleep 造超时：Windows 时钟粒度约 15.6ms，sleep(0.005) 可能只睡 0ms。
    # 直接把 started_at 往前拨，确定性造出"已超时"。
    budget = start_budget(deadline_ms=100)
    budget.started_at -= 1.0
    with pytest.raises(BudgetExceeded, match="请求预算"):
        check_deadline()


def test_deadline_not_exceeded():
    budget = start_budget(deadline_ms=10_000)
    budget.started_at -= 1.0          # 过去 1 秒，但预算 10 秒
    check_deadline()                   # 不应该抛


def test_no_budget_means_no_op():
    # 没有 start_budget 时，闸门全部放行（测试/脚本场景）
    register_tool("x", {})
    add_tokens({"total_tokens": 10**9})
    check_deadline()
