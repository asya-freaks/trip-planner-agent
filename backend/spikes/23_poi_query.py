"""用"景点名 + 意图"做 query，验证召回是否显著变好。

假设：卡片是具体事实，query 越具体召回越好。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.rag.index import KnowledgeIndex
from app.agent.rag.loader import load_cards
from app.agent.rag.retriever import Retriever

ROOT = Path(__file__).resolve().parents[1]
CARDS = load_cards(ROOT / "data" / "knowledge" / "beijing.json", verified_only=True)
RETRIEVER = Retriever(KnowledgeIndex.build(CARDS, cache_dir=ROOT / ".cache" / "rag"))

QUERIES = [
    "故宫博物院 预约 开放时间",
    "天安门广场 升旗 预约",
    "八达岭长城 怎么去",
    "中国国家博物馆 预约",
    "南锣鼓巷 值得去吗",
    "北京地铁 票价",
    "冬天 北京 穿什么",
]

for query in QUERIES:
    docs = RETRIEVER.search([query], city="北京", top_k=3)
    print(f"\nquery: {query}")
    if not docs:
        print("  （空）")
    for doc in docs:
        print(f"  {doc.score:.3f}  [{doc.card.id}] {doc.card.title}")
