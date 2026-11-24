"""轻量 Trace：span 树 + JSONL 追加落盘。

设计：
  * trace_id 按请求生成，放 ContextVar（跨节点、跨工具传递，不进 State）
  * span 栈也放 ContextVar：三个工具节点是并发的，实例上的普通 list 会被并行任务踩乱
  * 一行一个 span 追加写：进程崩了也不会丢整条链路
"""

import json
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

TRACE_DIR = Path(__file__).resolve().parents[2] / ".cache" / "traces"

# 当前 span 栈（每个 Task 一份副本，并行节点互不影响）
_span_stack: ContextVar[tuple[dict, ...]] = ContextVar("agent_span_stack", default=())


@dataclass
class Tracer:
    trace_id: str
    spans: list[dict] = field(default_factory=list)
    on_event: Callable[[dict], None] | None = None

    def _emit(self, event: dict) -> None:
        """实时事件出口（SSE 用）。任何异常都不能影响主流程。"""

        if self.on_event is None:
            return
        try:
            self.on_event(event)
        except Exception:
            pass

    @contextmanager
    def span(self, name: str, kind: str = "node", **attrs):
        stack = _span_stack.get()
        span = {
            "span_id": uuid.uuid4().hex[:8],
            "parent_id": stack[-1]["span_id"] if stack else None,
            "name": name,
            "kind": kind,
            "started_at": round(time.time(), 3),
            "ms": 0,
            "ok": True,
            "attrs": dict(attrs),
        }
        token = _span_stack.set(stack + (span,))
        started = time.perf_counter()
        self._emit({
            "type": "span_start",
            "trace_id": self.trace_id,
            "span_id": span["span_id"],
            "parent_id": span["parent_id"],
            "name": name,
            "kind": kind,
        })
        try:
            yield span
        except Exception as exc:
            span["ok"] = False
            span["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            _span_stack.reset(token)
            span["ms"] = int((time.perf_counter() - started) * 1000)
            self.spans.append(span)
            self._emit({
                "type": "span_end",
                "trace_id": self.trace_id,
                "span_id": span["span_id"],
                "parent_id": span["parent_id"],
                "name": name,
                "kind": kind,
                "ms": span["ms"],
                "ok": span["ok"],
                "tokens": span["attrs"].get("tokens"),
            })

    def current_span(self) -> dict | None:
        stack = _span_stack.get()
        return stack[-1] if stack else None

    def flush(self, directory: Path | str = TRACE_DIR) -> Path:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.trace_id}.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            for span in self.spans:
                handle.write(
                    json.dumps({"trace_id": self.trace_id, **span}, ensure_ascii=False) + "\n"
                )
        return path

    def total_tokens(self) -> int:
        return sum(
            int(span.get("attrs", {}).get("tokens", {}).get("total_tokens", 0))
            for span in self.spans
        )


_tracer: ContextVar[Tracer | None] = ContextVar("agent_tracer", default=None)


def start_trace(trace_id: str | None = None, on_event: Callable[[dict], None] | None = None) -> Tracer:
    tracer = Tracer(trace_id=trace_id or uuid.uuid4().hex[:8], on_event=on_event)
    _tracer.set(tracer)
    _span_stack.set(())
    return tracer


def current_tracer() -> Tracer | None:
    return _tracer.get()


def reset_trace() -> None:
    _tracer.set(None)
    _span_stack.set(())


def flush_trace() -> Path | None:
    tracer = current_tracer()
    if tracer is None:
        return None
    return tracer.flush()


def traced_node(name: str, fn):
    """把节点包一层：入口检查 deadline + 自动开 span。"""

    async def wrapper(state):
        from .guards import check_deadline

        check_deadline()
        tracer = current_tracer()
        if tracer is None:
            return await fn(state)
        with tracer.span(name, "node"):
            return await fn(state)

    wrapper.__name__ = name
    return wrapper
