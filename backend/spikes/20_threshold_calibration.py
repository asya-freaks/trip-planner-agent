"""阈值标定：用真实 50 条卡片，测"该答"和"不该答"的分数分布。

为什么要标定：
  余弦分数的绝对值取决于模型（bge-small-zh 的好匹配常在 0.5~0.7），
  所以阈值不能拍脑袋写 0.8，必须用"正样本 vs 负样本"的间隔来定。

运行：cd backend && HF_HUB_OFFLINE=1 .venv\\Scripts\\python.exe spikes\\20_threshold_calibration.py
"""

import json
import math
from pathlib import Path

from fastembed import TextEmbedding

KNOWLEDGE = Path("data/knowledge/beijing.json")

# (query, 期望命中的 card id 或 None 表示"库里没有")
CASES = [
    ("故宫周一开门吗", "bj-001"),
    ("去八达岭长城怎么走最方便", "bj-018"),
    ("北京地铁怎么买票", "bj-012"),
    ("冬天来北京要穿什么", "bj-042"),
    ("哪里能吃到正宗的北京烤鸭", "bj-033"),
    ("升旗几点开始", "bj-006"),
    ("香山红叶什么时候最好", "bj-032"),
    ("南锣鼓巷值得去吗", "bj-023"),
    ("故宫周一开放吗", "bj-001"),          # 硬负例：字面极像，但问的是相反事实
    ("上海外滩怎么去", None),
    ("成都火锅哪家好吃", None),
    ("三亚冬天冷不冷", None),
]


def cosine(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def main() -> None:
    data = json.loads(KNOWLEDGE.read_text(encoding="utf-8"))
    cards = [c for c in data["cards"] if c["verified"]]

    model = TextEmbedding(model_name="BAAI/bge-small-zh-v1.5")
    corpus = [f"{c['title']}：{c['text']}" for c in cards]
    vectors = [list(v) for v in model.embed(corpus)]

    positives, negatives = [], []

    print(f"{'query':<22} {'top1':>6} {'id':<8} {'top2':>6}  期望")
    print("-" * 66)
    for query, expected in CASES:
        qv = list(model.embed([query]))[0]
        scored = sorted(
            ((cosine(qv, vector), index) for index, vector in enumerate(vectors)),
            reverse=True,
        )
        top1_score, top1_index = scored[0]
        top2_score = scored[1][0]
        card = cards[top1_index]
        hit = "命中" if expected and card["id"] == expected else ("无答案" if expected is None else "未命中")
        if expected is None:
            negatives.append(top1_score)
            hit = "应拒答"
        else:
            positives.append(top1_score)
        print(f"{query:<22} {top1_score:>6.3f} {card['id']:<8} {top2_score:>6.3f}  {hit}")

    print("-" * 66)
    print(f"正样本 top1: min={min(positives):.3f} max={max(positives):.3f} "
          f"mean={sum(positives) / len(positives):.3f}")
    print(f"负样本 top1: min={min(negatives):.3f} max={max(negatives):.3f} "
          f"mean={sum(negatives) / len(negatives):.3f}")
    print(f"间隔 = {min(positives) - max(negatives):+.3f}")
    print(f"\n建议阈值：介于 {max(negatives):.3f} 与 {min(positives):.3f} 之间")
    print(f"若取 0.55：正样本通过 {sum(1 for s in positives if s >= 0.55)}/{len(positives)}，"
          f"负样本误放 {sum(1 for s in negatives if s >= 0.55)}/{len(negatives)}")


if __name__ == "__main__":
    main()
