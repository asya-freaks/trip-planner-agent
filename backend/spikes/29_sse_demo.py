"""SSE 实战：订阅事件流，打印顺序；再查 trace。

用 mock 模式（快、免费、确定）。
运行：cd backend && .venv\\Scripts\\python.exe spikes\\29_sse_demo.py
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ["AGENT_BACKEND"] = "mock"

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
    "free_text_input": "",
}


def main() -> None:
    client = TestClient(app)
    started = time.perf_counter()
    trace_id = None

    print("POST /api/trip/plan/stream")
    with client.stream("POST", "/api/trip/plan/stream", json=PAYLOAD) as response:
        print(f"status={response.status_code}  content-type={response.headers['content-type']}")
        trace_id = response.headers.get("X-Trace-Id")
        event = None
        for line in response.iter_lines():
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and event:
                raw = line.split(":", 1)[1].strip()
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    payload = {"raw": raw[:120]}
                elapsed = time.perf_counter() - started
                detail = ""
                if event == "span_end":
                    detail = f"ms={payload.get('ms')} ok={payload.get('ok')}"
                elif event == "final":
                    detail = f"status={payload.get('status')} ms={payload.get('ms')} " \
                             f"days={len((payload.get('plan') or {}).get('days', []))}"
                print(f"  [{elapsed:5.2f}s] {event:<12} {payload.get('name', '')} {detail}")
                event = None

    if trace_id:
        trace = client.get(f"/api/trip/trace/{trace_id}").json()
        print(f"\nGET /api/trip/trace/{trace_id}: span_count={trace['span_count']} "
              f"total_ms={trace['total_ms']}")
        for span in trace["spans"][:6]:
            print(f"  {span['kind']:<5} {span['name']:<20} {span['ms']:>4}ms parent={span['parent_id']}")


if __name__ == "__main__":
    main()
