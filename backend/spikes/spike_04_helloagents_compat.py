"""Spike 04：兼容性回归——装完 langchain-openai 后，openai SDK 被升到了 3.x，
而旧项目依赖的 hello-agents 0.2.9 是按 openai 1.x 写的。

这一步要回答：**旧链路还能不能跑？**
如果这里挂了，说明"新框架"和"旧框架"不能共存，A3 的工具层方案要重新选。

运行：cd backend && .venv\\Scripts\\python.exe spikes\\04_helloagents_compat.py
"""

import time

from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

import openai
from hello_agents import HelloAgentsLLM


def main():
    print("openai sdk :", openai.__version__)

    from importlib.metadata import version

    print("hello-agents:", version("hello-agents"))
    print("-" * 60)

    start = time.perf_counter()
    try:
        llm = HelloAgentsLLM()
        print(f"[OK] 构造 HelloAgentsLLM: provider={llm.provider}, model={llm.model}")
    except Exception as exc:
        print(f"[FAIL] 构造失败: {type(exc).__name__}: {exc}")
        return

    try:
        text = llm.invoke([{"role": "user", "content": "只回复两个字：收到"}])
        print(f"[OK] invoke 成功 ({time.perf_counter() - start:.1f}s): {str(text)[:100]}")
    except Exception as exc:
        print(f"[FAIL] invoke 失败 ({time.perf_counter() - start:.1f}s): {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
