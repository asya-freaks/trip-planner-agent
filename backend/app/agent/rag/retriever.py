"""检索：多 query 合并 + 阈值 + top-k。

设计要点：
  * 阈值 0.60 来自 12 条 query 的标定（正样本 min 0.637 / 负样本 max 0.554），
    写死常量并注释来源，扩展评测集后回来调。
  * 没有任何一条过阈值 → 返回空列表，由节点写 retrieval_miss，走"不注入"兜底。
"""

from dataclasses import dataclass

import numpy as np

from .index import KnowledgeIndex
from .loader import Card

# 标定依据：spikes/27_eval30.py，30 条用例（20 正 / 10 负，不加 city 过滤的最坏情况）
#   正样本 top1: min 0.621 / mean 0.701
#   负样本 top1: min 0.434 / max 0.609 / mean 0.520
# 间隔只有 0.012，非常脆弱：0.61 就能做到 20/20 + 0/10，但那是在 30 条上手调出来的。
# 取 0.62 留一点余量；新增难负例后必须重新标定。
DEFAULT_THRESHOLD = 0.62
DEFAULT_TOP_K = 4


@dataclass(frozen=True)
class RetrievedDoc:
    card: Card
    score: float


class Retriever:
    def __init__(
        self,
        index: KnowledgeIndex,
        top_k: int = DEFAULT_TOP_K,
        threshold: float = DEFAULT_THRESHOLD,
    ) -> None:
        self.index = index
        self.top_k = top_k
        self.threshold = threshold

    def search(
        self,
        queries: list[str],
        city: str | None = None,
        top_k: int | None = None,
        threshold: float | None = None,
    ) -> list[RetrievedDoc]:
        k = top_k or self.top_k
        minimum = self.threshold if threshold is None else threshold

        best: dict[str, RetrievedDoc] = {}
        for query in queries:
            if not query.strip():
                continue
            scores = self.index.scores(self.index.encode_query(query))
            for position in np.argsort(-scores)[:k]:
                card = self.index.cards[int(position)]
                score = float(scores[position])
                if city is not None and card.city != city:
                    continue
                if score < minimum:
                    continue
                previous = best.get(card.id)
                if previous is None or score > previous.score:
                    best[card.id] = RetrievedDoc(card=card, score=score)

        return sorted(best.values(), key=lambda doc: -doc.score)[:k]
