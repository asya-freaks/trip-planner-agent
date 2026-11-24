"""三道闸：深度 / 动作 / 成本。

  * 深度闸：由 graph 的 recursion_limit 负责（见 graph.py / runtime）
  * 动作闸：同一 (工具, 参数) 重复调用 → 拒绝；总调用数超限 → 拒绝
  * 成本闸：整请求 deadline + token 总量

为什么用 ContextVar 而不是模块级变量：
  asyncio 单线程跑多个协程，模块级可变状态会在 await 处被并发请求交叉改写。
  ContextVar 按 Task 隔离，每个请求一份预算。
"""

import json
import time
from contextvars import ContextVar
from dataclasses import dataclass, field


class BudgetExceeded(RuntimeError):
    """预算耗尽（时间 / token）。由路由捕获，返回 504。"""


class ToolCallRejected(BudgetExceeded):
    """动作闸：重复调用或超次数。"""


@dataclass
class Budget:
    max_tools: int = 20
    max_tokens: int = 30_000
    deadline_ms: int = 90_000
    started_at: float = field(default_factory=time.monotonic)
    tools_used: int = 0
    tokens_used: int = 0
    seen_calls: dict[str, int] = field(default_factory=dict)

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started_at) * 1000)

    def remaining_ms(self) -> int:
        return max(0, self.deadline_ms - self.elapsed_ms())

    def check_deadline(self) -> None:
        if self.remaining_ms() <= 0:
            raise BudgetExceeded(f"超过请求预算 {self.deadline_ms}ms")

    def register_tool(self, name: str, arguments: dict) -> None:
        key = name + ":" + json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
        if self.seen_calls.get(key):
            raise ToolCallRejected(f"重复调用被拒绝：{name}")
        if self.tools_used + 1 > self.max_tools:
            raise ToolCallRejected(f"工具调用超限（上限 {self.max_tools} 次）")
        self.seen_calls[key] = 1
        self.tools_used += 1

    def add_tokens(self, usage: dict) -> None:
        self.tokens_used += int(usage.get("total_tokens") or 0)
        if self.tokens_used > self.max_tokens:
            raise BudgetExceeded(f"token 超限：{self.tokens_used}/{self.max_tokens}")


_budget: ContextVar[Budget | None] = ContextVar("agent_budget", default=None)


def start_budget(**kwargs) -> Budget:
    budget = Budget(**kwargs)
    _budget.set(budget)
    return budget


def current_budget() -> Budget | None:
    return _budget.get()


def reset_budget() -> None:
    _budget.set(None)


def check_deadline() -> None:
    budget = current_budget()
    if budget is not None:
        budget.check_deadline()


def register_tool(name: str, arguments: dict) -> None:
    budget = current_budget()
    if budget is not None:
        budget.register_tool(name, arguments)


def add_tokens(usage: dict) -> None:
    budget = current_budget()
    if budget is not None:
        budget.add_tokens(usage)


class GuardedToolbox:
    """给工具箱套一层动作闸 + 计时 span。对上层保持同样的三个方法。"""

    def __init__(self, inner) -> None:
        self.inner = inner

    async def _guard(self, name: str, arguments: dict, factory):
        """factory 而不是 coroutine：先过闸，通过后才创建协程。

        否则被拒绝的调用会留下一个"从未 await"的协程对象（RuntimeWarning）。
        """

        from .trace import current_tracer

        register_tool(name, arguments)
        tracer = current_tracer()
        if tracer is None:
            return await factory()
        with tracer.span(f"tool.{name}", "tool", args=arguments):
            return await factory()

    async def search_pois(self, request):
        return await self._guard(
            "search_pois",
            {"city": request.city, "preferences": list(request.preferences)},
            lambda: self.inner.search_pois(request),
        )

    async def fetch_weather(self, request):
        return await self._guard(
            "fetch_weather",
            {"city": request.city},
            lambda: self.inner.fetch_weather(request),
        )

    async def search_hotels(self, request):
        return await self._guard(
            "search_hotels",
            {"city": request.city, "accommodation": request.accommodation},
            lambda: self.inner.search_hotels(request),
        )
