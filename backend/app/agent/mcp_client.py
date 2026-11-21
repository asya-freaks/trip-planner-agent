"""MCP stdio 会话：只管"和子进程说话"，不懂高德业务。

本段（A3-1）负责：
  1. 启动子进程 + 握手 + tools/list 探测
  2. 单次 call_tool，带超时
  3. 错误分类：业务错误不杀会话，连接故障才失效
  4. 关闭：AsyncExitStack 保证"出事也收摊"
  5. stderr 落文件，出错时能 tail 出来（Connection closed 的遗言）

启动方式（重要）：
  实测 `uvx amap-mcp-server` 每次启动要 25s（重新解析 + 安装 24 个包），
  而 `uv tool install` 装成常驻可执行文件后只要 ~1s。
  所以优先用装好的 exe，找不到才退回 uvx（慢，但零安装）。

设计对应 5 个概念：
  概念1 生命周期 → start()/close()/ready/失效重建
  概念2 stdio     → errlog 落文件，协议内容一律不打印
  概念3 握手      → initialize + tools/list，失败即不可用
  概念4 超时      → 单次 15s（SDK 120s 兜底），超时不当场重启
  概念5 上下文    → AsyncExitStack，异常路径也回收
"""

import asyncio
import os
import shutil
import tempfile
import time
from contextlib import AsyncExitStack
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# uvx 回退路径：pydantic<2.12 是给 amap-mcp-server 打的依赖漂移补丁
UVX_ARGS = ["--with", "pydantic<2.12", "amap-mcp-server"]


class McpSessionError(RuntimeError):
    """会话级故障：进程没起来、握手失败、连接断开。调用方应重建会话。"""


class ToolCallError(RuntimeError):
    """单次工具调用失败：超时，或服务端返回 isError。会话仍然可用。"""


def resolve_launch() -> tuple[str, list[str], str]:
    """优先用 uv tool install 装好的可执行文件；找不到再退回 uvx。"""

    found = shutil.which("amap-mcp-server")
    if found:
        return found, [], "installed"

    home_bin = Path.home() / ".local" / "bin" / "amap-mcp-server.exe"
    if home_bin.exists():
        return str(home_bin), [], "installed"

    return "uvx", UVX_ARGS, "uvx"


class AmapMcpSession:
    """一个进程内复用的 MCP 会话。不要每个请求都 new 一个。"""

    def __init__(
        self,
        api_key: str,
        command: str | None = None,
        args: list[str] | None = None,
        call_timeout: float = 15.0,
        startup_timeout: float = 90.0,
        read_timeout: float = 120.0,
        ping_timeout: float = 2.0,
        log_path: Path | None = None,
    ) -> None:
        if command is None and args is None:
            self.command, self.args, self.mode = resolve_launch()
        else:
            self.command = command or "uvx"
            self.args = args or []
            self.mode = "custom"

        self.api_key = api_key
        self.call_timeout = call_timeout
        self.startup_timeout = startup_timeout
        self.read_timeout = read_timeout
        self.ping_timeout = ping_timeout
        self.log_path = log_path or Path(tempfile.gettempdir()) / f"amap-mcp-{os.getpid()}.log"

        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._tools: dict[str, str] = {}
        self._stderr_file = None

    # ---------- 只读状态 ----------
    @property
    def ready(self) -> bool:
        return self._session is not None

    @property
    def tools(self) -> list[str]:
        return sorted(self._tools)

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    # ---------- 启动 ----------
    async def start(self) -> None:
        """幂等：已经启动就直接返回。失败会抛 McpSessionError 并已清理干净。"""

        if self._session is not None:
            return

        env = dict(os.environ)
        env["AMAP_MAPS_API_KEY"] = self.api_key
        params = StdioServerParameters(command=self.command, args=self.args, env=env)

        self._stderr_file = open(self.log_path, "a+", encoding="utf-8", errors="replace")
        stack = AsyncExitStack()

        started = time.perf_counter()
        try:
            read, write = await stack.enter_async_context(
                stdio_client(params, errlog=self._stderr_file)
            )
            # SDK 自己的读超时只当"兜底"，真正的时限由 wait_for 控制。
            # 这里必须 >= startup_timeout，否则会出现"我们以为 90s、实际 30s 就断"的鬼故事。
            session = await stack.enter_async_context(
                ClientSession(read, write, read_timeout_seconds=timedelta(seconds=self.read_timeout))
            )
            await asyncio.wait_for(session.initialize(), timeout=self.startup_timeout)
            listed = await asyncio.wait_for(session.list_tools(), timeout=self.startup_timeout)
        except asyncio.CancelledError:
            await stack.aclose()
            raise
        except Exception as exc:
            await stack.aclose()
            raise McpSessionError(
                f"启动 MCP 会话失败（{time.perf_counter() - started:.1f}s，mode={self.mode}，"
                f"command={self.command}）：{type(exc).__name__}: {exc}\n"
                f"--- 子进程 stderr 末尾 ---\n" + "\n".join(self.stderr_tail(8))
            ) from exc

        self._stack = stack
        self._session = session
        self._tools = {tool.name: tool.description or "" for tool in listed.tools}

    # ---------- 调用 ----------
    async def call_tool(self, name: str, arguments: dict | None = None) -> str:
        """返回文本内容。

        错误分类：
          * 超时            → ToolCallError，会话不动（id 关联让迟到响应自愈）
          * isError=True    → ToolCallError，这是业务错误，不杀会话
          * 其他异常        → 先 ping 探活：活着 = 请求级错误；死了 = 失效并抛 McpSessionError
        """

        if self._session is None:
            raise McpSessionError("会话未启动，先 await start()")

        try:
            result = await asyncio.wait_for(
                self._session.call_tool(name, arguments or {}), timeout=self.call_timeout
            )
        except asyncio.TimeoutError as exc:
            raise ToolCallError(f"{name} 超时（{self.call_timeout}s）") from exc
        except Exception as exc:
            if await self._is_alive():
                raise ToolCallError(
                    f"{name} 调用异常（会话仍存活）：{type(exc).__name__}: {exc}"
                ) from exc
            await self._invalidate()
            raise McpSessionError(f"{name} 调用失败，会话已失效：{type(exc).__name__}: {exc}") from exc

        text = "\n".join(item.text for item in result.content if getattr(item, "text", None))
        if result.isError:
            raise ToolCallError(f"{name} 返回错误：{text[:300]}")
        return text

    async def _is_alive(self) -> bool:
        """用协议自带的 ping 探活，而不是靠异常类型猜。"""

        if self._session is None:
            return False
        try:
            await asyncio.wait_for(self._session.send_ping(), timeout=self.ping_timeout)
            return True
        except asyncio.CancelledError:
            raise
        except Exception:
            return False

    # ---------- 关闭 ----------
    async def close(self) -> None:
        await self._invalidate()
        if self._stderr_file is not None:
            self._stderr_file.close()
            self._stderr_file = None

    async def _invalidate(self) -> None:
        if self._stack is not None:
            await self._stack.aclose()
            self._stack = None
        self._session = None

    # ---------- 诊断 ----------
    def stderr_tail(self, lines: int = 10) -> list[str]:
        if self._stderr_file is None:
            try:
                content = self.log_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return []
            return [line for line in content.splitlines() if line.strip()][-lines:]

        self._stderr_file.flush()
        self._stderr_file.seek(0)
        content = self._stderr_file.read()
        return [line for line in content.splitlines() if line.strip()][-lines:]
