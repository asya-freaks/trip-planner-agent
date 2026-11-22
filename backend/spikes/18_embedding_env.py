"""诊断：fastembed 支持哪些中文模型？HuggingFace 通不通？"""

import os
import time

import httpx
from fastembed import TextEmbedding

models = [m["model"] for m in TextEmbedding.list_supported_models()]
print("支持的中文/多语模型:")
for name in models:
    lowered = name.lower()
    if "zh" in lowered or "multilingual" in lowered or "bge" in lowered:
        print("  -", name)

print("\nHF_ENDPOINT =", os.getenv("HF_ENDPOINT"))

for url in ("https://huggingface.co", "https://hf-mirror.com"):
    started = time.perf_counter()
    try:
        response = httpx.get(url, timeout=12, follow_redirects=True)
        print(f"{url:<28} {response.status_code}  {time.perf_counter() - started:.1f}s")
    except Exception as exc:
        print(f"{url:<28} ERROR {type(exc).__name__}: {str(exc)[:100]}")
