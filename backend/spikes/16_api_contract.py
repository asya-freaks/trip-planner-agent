"""A5 手工验收：走真实 HTTP 路由，内部用夹具工具箱 + 真实 LLM。

为什么用夹具：高德此刻 40s+/次，全链路会超时；
契约回归要验的是"路由 → 图 → 响应模型"，数据来源可以替换。

运行：cd backend && .venv\\Scripts\\python.exe spikes\\16_api_contract.py
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ["AGENT_BACKEND"] = "fixture"   # 必须在第一次请求前设置

from fastapi.testclient import TestClient

from app.api.main import app

PAYLOAD = {
    "city": "北京",
    "start_date": "2026-11-21",
    "end_date": "2026-11-23",
    "travel_days": 3,
    "transportation": "公共交通",
    "accommodation": "经济型酒店",
    "preferences": ["历史文化"],
    "free_text_input": "希望节奏慢一点",
}


def main() -> None:
    client = TestClient(app)

    print("health:", client.get("/api/trip/health").json())

    started = time.perf_counter()
    response = client.post("/api/trip/plan", json=PAYLOAD)
    elapsed = time.perf_counter() - started

    print(f"\nstatus={response.status_code}  耗时={elapsed:.1f}s")
    print("X-Trace-Id:", response.headers.get("X-Trace-Id"))

    body = response.json()
    print("success:", body.get("success"))
    print("message:", body.get("message"))

    data = body.get("data")
    if not data:
        print("无 data:", json.dumps(body, ensure_ascii=False)[:500])
        return

    print(f"days={len(data['days'])}  budget={data['budget']['total']}  weather={len(data['weather_info'])}")
    for day in data["days"]:
        print(f"  {day['date']}  " + "、".join(a["name"] for a in day["attractions"]))

    # 前端真正依赖的字段路径逐条断言
    checks = {
        "data.days[].attractions[].location.longitude": data["days"][0]["attractions"][0]["location"]["longitude"],
        "data.days[].meals[].type": data["days"][0]["meals"][0]["type"],
        "data.days[].hotel.name": data["days"][0]["hotel"]["name"],
        "data.budget.total": data["budget"]["total"],
    }
    print("\n契约字段:")
    for path, value in checks.items():
        print(f"  [OK] {path} = {value!r}")

    text = json.dumps(data, ensure_ascii=False, indent=2)
    print(f"\n--- data JSON（前 900 字符，共 {len(text)}）---")
    print(text[:900])


if __name__ == "__main__":
    main()
