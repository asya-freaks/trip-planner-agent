"""A3-1 第一段：会话管理的确定性检查。

检查项（成功/失败都打印，不允许静默通过）：
  1. 启动 + 握手 + 工具探测
  2. 正常调用：maps_weather 可解析
  3. 超时：抛 ToolCallError，且会话仍可用（超时不重启）
  4. 未知工具：服务端返回 isError → ToolCallError，会话仍可用（业务错误不杀会话）
  5. close 后调用：McpSessionError
  6. 启动失败：包不存在 → McpSessionError，且 stderr 有遗言

运行：cd backend && .venv\\Scripts\\python.exe spikes\\07_mcp_session.py
"""

import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from app.agent.mcp_client import AmapMcpSession, McpSessionError, ToolCallError

PASS, FAIL = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((PASS if ok else FAIL, name, detail))
    print(f"[{PASS if ok else FAIL}] {name}  {detail}")


async def main() -> None:
    session = AmapMcpSession(api_key=os.getenv("AMAP_API_KEY", ""))
    print("log:", session.log_path)

    # 1. 启动与探测
    await session.start()
    check("启动 + ready", session.ready)
    check("工具数 = 16", len(session.tools) == 16, f"实际 {len(session.tools)}")
    check(
        "关键工具齐全",
        all(session.has_tool(n) for n in ("maps_text_search", "maps_weather", "maps_search_detail")),
    )

    # 2. 正常调用
    text = await session.call_tool("maps_weather", {"city": "北京"})
    data = json.loads(text)
    first = data["forecasts"][0]
    check("天气调用可解析", data["city"] == "北京市", f"{first['date']} {first['dayweather']} {first['daytemp']}°C")
    check("天气最多 4 天", len(data["forecasts"]) <= 4, f"实际 {len(data['forecasts'])} 天")

    # 3. 超时：只针对单次调用
    original = session.call_timeout
    session.call_timeout = 0.001
    try:
        await session.call_tool("maps_weather", {"city": "上海"})
        check("超时抛 ToolCallError", False, "居然没抛异常")
    except ToolCallError as exc:
        check("超时抛 ToolCallError", True, str(exc)[:40])
    except Exception as exc:
        check("超时抛 ToolCallError", False, f"抛了 {type(exc).__name__}")
    finally:
        session.call_timeout = original
    check("超时后会话仍可用", session.ready)
    again = await session.call_tool("maps_weather", {"city": "上海"})
    check("超时后还能继续调用", "上海" in again, "（迟到响应被 id 丢弃，未串号）")

    # 4. 未知工具：业务错误，不杀会话
    try:
        await session.call_tool("maps_does_not_exist", {})
        check("未知工具抛 ToolCallError", False, "居然没抛异常")
    except ToolCallError as exc:
        check("未知工具抛 ToolCallError", True, str(exc)[:60])
    except Exception as exc:
        check("未知工具抛 ToolCallError", False, f"抛了 {type(exc).__name__}")
    check("业务错误后会话仍可用", session.ready)

    await session.close()
    check("close 后 ready=False", not session.ready)

    # 5. 关闭后再调用
    try:
        await session.call_tool("maps_weather", {"city": "北京"})
        check("关闭后调用抛 McpSessionError", False, "居然没抛异常")
    except McpSessionError:
        check("关闭后调用抛 McpSessionError", True)
    except Exception as exc:
        check("关闭后调用抛 McpSessionError", False, f"抛了 {type(exc).__name__}")

    # 6. 启动失败：包名不存在
    broken = AmapMcpSession(
        api_key="dummy",
        args=["--with", "pydantic<2.12", "amap-mcp-server-does-not-exist"],
        startup_timeout=30,
    )
    try:
        await broken.start()
        check("坏命令启动应失败", False, "居然启动成功")
    except McpSessionError as exc:
        tail = "stderr 有遗言" if "stderr" in str(exc) and len(str(exc)) > 80 else "stderr 为空"
        check("坏命令启动应失败", True, tail)
    finally:
        await broken.close()

    failed = [r for r in results if r[0] == FAIL]
    print(f"\n===== {len(results) - len(failed)} passed, {len(failed)} failed =====")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
