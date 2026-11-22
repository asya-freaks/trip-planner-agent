"""RAG spike：确定 embedding 方案（只测能力，不写业务代码）。

Part 1  当前 LLM 端点是否支持 /embeddings（试几个常见 model 名）
Part 2  fastembed 是否可用（bge-small-zh），维度 / 编码耗时
Part 3  50 条数据的检索耗时 + 余弦相似度排序

运行：cd backend && .venv\\Scripts\\python.exe spikes\\17_embedding_probe.py
"""

import json
import math
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

BASE = (os.getenv("LLM_BASE_URL") or "").rstrip("/")
KEY = os.getenv("LLM_API_KEY") or ""


def part1_endpoint() -> bool:
    print("=" * 70)
    print("Part 1: 端点是否支持 /embeddings")
    print("  base_url =", BASE)

    import httpx

    for model in ("deepseek-embedding", "text-embedding-3-small", "bge-m3", "embedding-3"):
        started = time.perf_counter()
        try:
            response = httpx.post(
                f"{BASE}/embeddings",
                headers={"Authorization": f"Bearer {KEY}"},
                json={"model": model, "input": ["北京故宫周一闭馆"]},
                timeout=20,
            )
            elapsed = time.perf_counter() - started
            print(f"  {model:<24} {response.status_code}  {elapsed:.1f}s  {response.text[:120]}")
            if response.status_code == 200:
                print("  => 支持，可以直接用现成端点")
                return True
        except Exception as exc:
            print(f"  {model:<24} ERROR {type(exc).__name__}: {exc}")

    print("  => 不支持（或没有可用 model 名）")
    return False


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def part2_and_3_fastembed() -> None:
    print("\n" + "=" * 70)
    print("Part 2: fastembed（本地 ONNX）")

    try:
        from fastembed import TextEmbedding
    except ImportError:
        print("  fastembed 未安装 —— 跳过（先运行 pip install fastembed）")
        return

    started = time.perf_counter()
    model = TextEmbedding(model_name="BAAI/bge-small-zh-v1.5")
    print(f"  模型加载: {time.perf_counter() - started:.2f}s")

    docs = [
        "故宫博物院周一全天闭馆，旺季需提前 7 天在官方小程序实名预约。",
        "八达岭长城建议早上 7 点前出发，德胜门坐 877 路直达，车程约 70 分钟。",
        "北京地铁支持亿通行 App 扫码，单程 3 元起，一日票 20 元不限次。",
        "国家博物馆免费，但需提前 1-7 天预约，周一闭馆。",
        "南锣鼓巷商业化严重，建议从北口进、绕到雨儿胡同看老院子。",
    ]
    started = time.perf_counter()
    doc_vectors = list(model.embed(docs))
    encode_time = time.perf_counter() - started
    print(f"  编码 {len(docs)} 条: {encode_time:.3f}s  dim={len(doc_vectors[0])}")

    query = "故宫周一开门吗"
    started = time.perf_counter()
    query_vector = list(model.embed([query]))[0]
    query_time = time.perf_counter() - started

    scored = sorted(
        ((cosine(list(query_vector), list(vector)), i) for i, vector in enumerate(doc_vectors)),
        reverse=True,
    )
    print(f"  查询编码: {query_time * 1000:.1f}ms")
    print(f"  查询: {query}")
    for score, index in scored[:3]:
        print(f"    {score:.3f}  {docs[index][:38]}")

    print("\n" + "=" * 70)
    print("Part 3: 50 条数据规模下的检索耗时")
    fifty = (docs * 10)[:50]
    started = time.perf_counter()
    fifty_vectors = list(model.embed(fifty))
    encode_all = time.perf_counter() - started
    corpus = [list(v) for v in fifty_vectors]

    started = time.perf_counter()
    for _ in range(20):
        qv = list(model.embed([query]))[0]
        _ = sorted((cosine(list(qv), v) for v in corpus), reverse=True)
    per_query = (time.perf_counter() - started) / 20 * 1000
    print(f"  一次性编码 50 条: {encode_all:.2f}s")
    print(f"  单次查询（编码+50 条打分）: {per_query:.1f}ms")


if __name__ == "__main__":
    supported = part1_endpoint()
    if not supported:
        part2_and_3_fastembed()
