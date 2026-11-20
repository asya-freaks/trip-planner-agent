"""Spike 01：探测当前 LLM 中转站支持哪种"结构化输出"。

要回答的问题：compose 节点能不能直接拿到一个 Pydantic 对象，还是必须走
"提示词约束 + 解析 + 校验"的兜底路线。

四层递进，任何一层失败都不影响其他层继续跑：
  A. openai SDK 普通对话            —— 先证明网络与密钥可用
  B. openai SDK response_format=json_object —— JSON 模式（最宽松）
  C. openai SDK response_format=json_schema —— 严格模式（最理想）
  D. ChatOpenAI.with_structured_output(method="json_schema")
  E. ChatOpenAI.with_structured_output(method="function_calling")

运行：cd backend && .venv\\Scripts\\python.exe spikes\\01_llm_structured.py
"""

import os
import time
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

MODEL = os.getenv("LLM_MODEL_ID")
API_KEY = os.getenv("LLM_API_KEY")
BASE_URL = os.getenv("LLM_BASE_URL")

PROMPT = "规划杭州2日游，给2个景点名称和大致经纬度。只输出JSON。"


class Attraction(BaseModel):
    name: str
    longitude: float
    latitude: float


class DayIdea(BaseModel):
    city: str
    days: int
    attractions: list[Attraction]


def run(title, fn):
    start = time.perf_counter()
    try:
        out = fn()
        cost = time.perf_counter() - start
        print(f"[OK]   {title}  ({cost:.1f}s)")
        print(f"       {str(out)[:280]}")
        return True
    except Exception as exc:
        cost = time.perf_counter() - start
        print(f"[FAIL] {title}  ({cost:.1f}s)")
        print(f"       {type(exc).__name__}: {str(exc)[:400]}")
        return False


def main():
    print("=" * 70)
    print("model   :", MODEL)
    print("base_url:", BASE_URL)
    print("api_key :", (API_KEY[:4] + "..." + API_KEY[-2:]) if API_KEY else "<empty>")
    print("=" * 70)

    from openai import OpenAI

    client = OpenAI(api_key=API_KEY, base_url=BASE_URL, timeout=60, max_retries=0)

    def call(**kwargs):
        return client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "user", "content": PROMPT}],
            temperature=0,
            **kwargs,
        )

    # A. 连通性
    run("A. 普通对话", lambda: call().choices[0].message.content)

    # B. JSON 模式（只保证"是 JSON"，不保证字段）
    run("B. response_format=json_object",
        lambda: call(response_format={"type": "json_object"}).choices[0].message.content)

    # C. 严格 schema（用最简 schema，排除 pydantic 的 $defs 干扰）
    simple_schema = {
        "type": "object",
        "properties": {"city": {"type": "string"}, "days": {"type": "integer"}},
        "required": ["city", "days"],
        "additionalProperties": False,
    }
    run("C. response_format=json_schema",
        lambda: call(response_format={
            "type": "json_schema",
            "json_schema": {"name": "CityDays", "strict": True, "schema": simple_schema},
        }).choices[0].message.content)

    # D/E. LangChain 的真实调用路径
    from langchain_openai import ChatOpenAI

    llm = ChatOpenAI(
        model=MODEL,
        api_key=API_KEY,
        base_url=BASE_URL,
        temperature=0,
        timeout=60,
        max_retries=0,
    )

    for method in ("json_schema", "function_calling"):
        try:
            structured = llm.with_structured_output(DayIdea, method=method)
        except Exception as exc:
            print(f"[SKIP] with_structured_output(method={method}) 不支持: {exc}")
            continue
        run(f"{'D' if method == 'json_schema' else 'E'}. with_structured_output({method})",
            lambda s=structured: s.invoke(PROMPT))


if __name__ == "__main__":
    main()
