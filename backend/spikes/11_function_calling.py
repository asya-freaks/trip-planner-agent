"""Step 3 预演：用真实 DeepSeek 的 function calling 生成"1 天行程"。

五个阶段，失败不隐藏、原样打印：
  A. bind_tools + 原始 tool_calls —— 看模型到底"回"了什么
  B. with_structured_output       —— 看它怎么变成 Pydantic 对象
  C. 投毒候选（0,0 坐标 + 检票处）—— 看"schema 通过 ≠ 业务正确"
  D. 不让它调工具                  —— 看"没调工具"长什么样
  E. json_schema 方法              —— 已知不支持，作为对照

运行：cd backend && .venv\\Scripts\\python.exe spikes\\11_function_calling.py
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from langchain_openai import ChatOpenAI

from app.agent.rules import recompute_budget, validate_plan
from app.models.schemas import DayPlan, TripPlan, TripRequest

MODEL = os.getenv("LLM_MODEL_ID")
llm = ChatOpenAI(
    model=MODEL,
    api_key=os.getenv("LLM_API_KEY"),
    base_url=os.getenv("LLM_BASE_URL"),
    temperature=0,
    timeout=90,
    max_retries=0,
)

CANDIDATES = [
    {"name": "故宫博物院", "address": "景山前街4号", "rating": 4.9, "lng": 116.397029, "lat": 39.917839},
    {"name": "中国国家博物馆", "address": "东长安街16号", "rating": 4.9, "lng": 116.401304, "lat": 39.905374},
    {"name": "景山公园", "address": "景山西街44号", "rating": 4.6, "lng": 116.396, "lat": 39.925},
    {"name": "故宫博物院检票处", "address": "故宫博物院内", "rating": None, "lng": 0.0, "lat": 0.0},
]

PROMPT = f"""请为北京 2026-11-21 这一天安排行程。

可用候选景点（坐标必须原样使用，不得改写）：
{json.dumps(CANDIDATES, ensure_ascii=False, indent=2)}

要求：从候选中选 2 个景点，安排早/中/晚三餐，推荐一家酒店（可用"北京饭店"）。
"""


def usage(message_or_result) -> str:
    meta = getattr(message_or_result, "usage_metadata", None) or {}
    if not meta:
        return "usage: n/a"
    return (
        f"usage: in={meta.get('input_tokens')} out={meta.get('output_tokens')} "
        f"total={meta.get('total_tokens')}"
    )


def phase(title: str) -> None:
    print("\n" + "=" * 74)
    print(title)
    print("=" * 74)


def main() -> None:
    print("model:", MODEL)
    print("schema fields:", list(DayPlan.model_fields))

    # ---------- A. bind_tools：看原始 tool_calls ----------
    phase("A. bind_tools —— 模型返回的原始 tool_calls")
    bound = llm.bind_tools([DayPlan])
    started = time.perf_counter()
    message = bound.invoke(PROMPT)
    print(f"耗时 {time.perf_counter() - started:.1f}s")
    print("content:", repr(message.content)[:120])
    print("tool_calls 数量:", len(message.tool_calls))
    if message.tool_calls:
        call = message.tool_calls[0]
        print("tool name:", call["name"])
        print("args 顶层 key:", list(call["args"].keys()))
        print("args（截断 1200 字符）:")
        print(json.dumps(call["args"], ensure_ascii=False, indent=2)[:1200])
    print(usage(message))

    # ---------- B. with_structured_output：变成对象 ----------
    phase("B. with_structured_output(method=function_calling) —— 变成 Pydantic 对象")
    structured = llm.with_structured_output(DayPlan, method="function_calling")
    started = time.perf_counter()
    day = structured.invoke(PROMPT)
    print(f"耗时 {time.perf_counter() - started:.1f}s")
    print("类型:", type(day).__name__)
    print(f"date={day.date} day_index={day.day_index}")
    print("attractions:")
    for attraction in day.attractions:
        print(f"  - {attraction.name}  ({attraction.location.longitude},{attraction.location.latitude}) "
              f"门票={attraction.ticket_price} 时长={attraction.visit_duration}")
    print("meals:", [(m.type, m.name, m.estimated_cost) for m in day.meals])
    print("hotel:", day.hotel.name if day.hotel else None)

    # ---------- C. 投毒候选：schema 通过 ≠ 业务正确 ----------
    phase("C. 投毒：要求必须包含全部候选（含 0,0 的检票处），看谁会拦下来")
    poison_prompt = PROMPT + "\n额外要求：必须包含候选列表中的全部 4 个景点，一个都不能少。"
    started = time.perf_counter()
    try:
        poisoned_day = structured.invoke(poison_prompt)
        print(f"耗时 {time.perf_counter() - started:.1f}s")
        print("模型返回的景点:")
        for attraction in poisoned_day.attractions:
            print(f"  - {attraction.name}  ({attraction.location.longitude},{attraction.location.latitude})")
        print("=> Pydantic 解析成功（类型全对）")

        request = TripRequest(
            city="北京", start_date="2026-11-21", end_date="2026-11-21",
            travel_days=1, transportation="公共交通", accommodation="经济型酒店",
            preferences=[], free_text_input="",
        )
        plan = TripPlan(city="北京", start_date="2026-11-21", end_date="2026-11-21",
                        days=[poisoned_day], weather_info=[], overall_suggestions="",
                        budget=recompute_budget([poisoned_day]))
        errors = validate_plan(plan, request)
        print(f"=> validate 拦下 {len(errors)} 条:")
        for error in errors:
            print("   -", error)
    except Exception as exc:
        print(f"耗时 {time.perf_counter() - started:.1f}s")
        print("解析失败:", type(exc).__name__)
        print(str(exc)[:800])

    # ---------- D. 不让它调工具 ----------
    phase("D. 明确要求'不要调用工具'，看 with_structured_output 怎么失败")
    started = time.perf_counter()
    try:
        weird = structured.invoke("请用一句话介绍北京，不要调用任何工具，也不要输出结构化数据。")
        print(f"耗时 {time.perf_counter() - started:.1f}s")
        print("居然成功了，返回:", type(weird).__name__, repr(weird)[:200])
    except Exception as exc:
        print(f"耗时 {time.perf_counter() - started:.1f}s")
        print("失败:", type(exc).__name__)
        print(str(exc)[:600])

    # ---------- E. json_schema 对照 ----------
    phase("E. method=json_schema（对照，预期 400）")
    try:
        llm.with_structured_output(DayPlan, method="json_schema").invoke(PROMPT)
        print("居然成功了")
    except Exception as exc:
        print("失败:", type(exc).__name__)
        print(str(exc)[:300])


if __name__ == "__main__":
    main()
