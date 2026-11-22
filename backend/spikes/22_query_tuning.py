"""Query 构造调优：同一批卡片，不同 query 写法的召回对比。

背景：`北京 预约 开放时间 交通 避坑` 这种"大而全"的 query 召不回任何卡片，
说明向量被长句稀释。试几种更短、更具体的写法。

运行：cd backend && HF_HUB_OFFLINE=1 .venv\\Scripts\\python.exe spikes\\22_query_tuning.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.rag.index import KnowledgeIndex
from app.agent.rag.loader import load_cards
from app.agent.rag.retriever import Retriever

ROOT = Path(__file__).resolve().parents[1]
CARDS = load_cards(ROOT / "data" / "knowledge" / "beijing.json", verified_only=True)
INDEX = KnowledgeIndex.build(CARDS, cache_dir=ROOT / ".cache" / "rag")

VARIANTS = {
    "A 长句合并": ["北京 预约 开放时间 交通 避坑"],
    "B 短句拆分": ["北京 预约", "北京 开放时间", "北京 交通", "北京 避坑"],
    "C 意图句": ["北京旅行注意事项"],
    "D 偏好": ["北京 历史文化"],
    "E 去城市词": ["预约", "开放时间", "交通", "避坑"],
    "F 场景句": ["去北京要注意什么", "北京哪些景点要预约"],
}


def main() -> None:
    retriever = Retriever(INDEX)
    for name, queries in VARIANTS.items():
        docs = retriever.search(queries, city="北京", top_k=4)
        ids = [(doc.card.id, round(doc.score, 3)) for doc in docs]
        print(f"{name:<10} {queries}")
        print(f"{'':<10} -> {ids if ids else '（空，全部低于阈值）'}")
    print()


if __name__ == "__main__":
    main()
