"""诊断 D 阶段：当明确要求"不要调用工具"时，底层到底发生了什么？

分别看：
  1. bind_tools 的原始返回：有没有 tool_calls？content 是什么？
  2. with_structured_output 的返回：对象从哪来的？

运行：cd backend && .venv\\Scripts\\python.exe spikes\\12_no_tool_call.py
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from langchain_openai import ChatOpenAI

from app.models.schemas import DayPlan

llm = ChatOpenAI(
    model=os.getenv("LLM_MODEL_ID"),
    api_key=os.getenv("LLM_API_KEY"),
    base_url=os.getenv("LLM_BASE_URL"),
    temperature=0,
    timeout=90,
    max_retries=0,
)

PROMPT = "请用一句话介绍北京，不要调用任何工具，也不要输出结构化数据。"

print("===== 1. bind_tools 原始返回 =====")
message = llm.bind_tools([DayPlan]).invoke(PROMPT)
print("finish_reason:", message.response_metadata.get("finish_reason"))
print("tool_calls:", len(message.tool_calls))
print("content:", repr(message.content)[:300])
if message.tool_calls:
    print("args:", json.dumps(message.tool_calls[0]["args"], ensure_ascii=False)[:600])

print("\n===== 2. with_structured_output 返回 =====")
result = llm.with_structured_output(DayPlan, method="function_calling").invoke(PROMPT)
print("type:", type(result).__name__)
print("raw:", repr(result)[:400])

print("\n===== 3. 同一提示词再跑一次 bind_tools（看是否稳定）=====")
again = llm.bind_tools([DayPlan]).invoke(PROMPT)
print("tool_calls:", len(again.tool_calls), "content:", repr(again.content)[:120])
