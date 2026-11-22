"""RAG 演示 + 检索评测（真实 50 条卡片）。

  Part 1  单条 query 的 top-k 命中与分数（看得到原文）
  Part 2  节点实际使用的"多 query 合并"效果
  Part 3  hit@4 评测（用可接受集合，而不是唯一正确答案）

运行：cd backend && HF_HUB_OFFLINE=1 .venv\\Scripts\\python.exe spikes\\21_rag_demo.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.rag.index import KnowledgeIndex
from app.agent.rag.loader import load_cards
from app.agent.rag.retriever import Retriever

KNOWLEDGE = Path(__file__).resolve().parents[1] / "data" / "knowledge" / "beijing.json"
CACHE = Path(__file__).resolve().parents[1] / ".cache" / "rag"

EVAL_CASES = [
    ("故宫周一开门吗", {"bj-001"}),
    ("去八达岭长城怎么走最方便", {"bj-017", "bj-018"}),
    ("北京地铁怎么买票", {"bj-012", "bj-013"}),
    ("冬天来北京要穿什么", {"bj-042"}),
    ("哪里能吃到正宗的北京烤鸭", {"bj-033"}),
    ("升旗几点开始", {"bj-006"}),
    ("香山红叶什么时候最好", {"bj-032"}),
    ("南锣鼓巷值得去吗", {"bj-023"}),
    ("故宫周一开放吗", {"bj-001"}),
    ("上海外滩怎么去", set()),          # 应拒答
    ("成都火锅哪家好吃", set()),        # 应拒答
    ("三亚冬天冷不冷", set()),          # 应拒答
]


def main() -> None:
    cards = load_cards(KNOWLEDGE, verified_only=True)
    index = KnowledgeIndex.build(cards, cache_dir=CACHE)
    retriever = Retriever(index)
    print(f"知识库: {len(cards)} 条  index shape={index.vectors.shape}\n")

    print("=" * 74)
    print("Part 1: 单 query top-3")
    print("=" * 74)
    for query in ("故宫周一开门吗", "去八达岭长城怎么走最方便", "冬天来北京要穿什么"):
        docs = retriever.search([query], city="北京", top_k=3)
        print(f"\nquery: {query}")
        for doc in docs:
            print(f"  {doc.score:.3f}  [{doc.card.id}] {doc.card.title}")
            print(f"         {doc.card.text[:60]}...")

    print("\n" + "=" * 74)
    print("Part 2: 节点实际用的多 query 合并（北京 + 历史文化 + 慢节奏）")
    print("=" * 74)
    queries = ["北京 预约 开放时间 交通 避坑", "北京 历史文化 希望节奏慢一点"]
    docs = retriever.search(queries, city="北京", top_k=4)
    print("queries:", queries)
    for doc in docs:
        print(f"  {doc.score:.3f}  [{doc.card.id}] {doc.card.title}")

    print("\n" + "=" * 74)
    print("Part 3: hit@4 评测（可接受集合，非唯一答案）")
    print("=" * 74)
    hits = 0
    false_positive = 0
    for query, acceptable in EVAL_CASES:
        docs = retriever.search([query], city="北京", top_k=4)
        ids = [doc.card.id for doc in docs]
        if acceptable:
            ok = bool(set(ids) & acceptable)
            hits += 1 if ok else 0
            mark = "命中" if ok else "未命中"
        else:
            ok = not ids
            false_positive += 0 if ok else 1
            mark = "正确拒答" if ok else "误放"
        print(f"  {mark:<6} {query:<22} -> {ids}")

    positives = sum(1 for _, acceptable in EVAL_CASES if acceptable)
    negatives = len(EVAL_CASES) - positives
    print(f"\n正样本 hit@4: {hits}/{positives} = {hits / positives:.2f}")
    print(f"负样本误放:   {false_positive}/{negatives}")
    print(f"阈值={retriever.threshold}  top_k={retriever.top_k}")


if __name__ == "__main__":
    main()
