"""30 条评测集 + 阈值重标定 + 周一冲突校验演示。

评测口径：
  * 不加 city 过滤（最严），只看语义分数能不能分开"该答/不该答"
  * 正样本 hit@4：top4 里有没有可接受卡片，且分数 >= 阈值
  * 负样本误放：top4 里有任意一条 >= 阈值
  * 阈值在 0.45~0.75 上扫描，取准确率最高者

运行：cd backend && HF_HUB_OFFLINE=1 .venv\\Scripts\\python.exe spikes\\27_eval30.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.rag.index import KnowledgeIndex
from app.agent.rag.loader import load_cards
from app.agent.rag.retriever import Retriever
from app.agent.rules import audit_closure_conflicts
from app.models.schemas import Attraction, DayPlan, Hotel, Location, Meal, TripPlan

ROOT = Path(__file__).resolve().parents[1]

# (query, 可接受卡片 id 集合；空集合 = 应该拒答)
CASES = [
    # ---- 20 条正样本 ----
    ("故宫周一开门吗", {"bj-001"}),
    ("故宫几点停止入场", {"bj-001"}),
    ("国家博物馆怎么预约", {"bj-002", "bj-009"}),
    ("国博要门票吗", {"bj-002", "bj-009"}),
    ("升旗几点开始", {"bj-006"}),
    ("去八达岭长城怎么走", {"bj-017", "bj-018"}),
    ("长城坐高铁还是公交", {"bj-017", "bj-018"}),
    ("北京地铁怎么买票", {"bj-012", "bj-013"}),
    ("机场线怎么坐", {"bj-014"}),
    ("首都机场和大兴机场有什么区别", {"bj-015"}),
    ("冬天来北京穿什么", {"bj-042"}),
    ("香山红叶什么时候最好", {"bj-032"}),
    ("南锣鼓巷值得去吗", {"bj-023"}),
    ("烤鸭怎么点", {"bj-033"}),
    ("哪里能吃炸酱面", {"bj-034"}),
    ("豆汁是什么味道", {"bj-035"}),
    ("铜锅涮肉怎么吃", {"bj-036"}),
    ("周一在北京能去哪", {"bj-044"}),
    ("行李可以寄存吗", {"bj-046"}),
    ("北京什么时候去最好", {"bj-039"}),
    # ---- 10 条负样本：5 个跨城市 + 5 个同城无关 ----
    ("上海外滩怎么去", set()),
    ("成都火锅哪家好吃", set()),
    ("三亚冬天冷不冷", set()),
    ("西安兵马俑怎么去", set()),
    ("杭州西湖怎么玩", set()),
    ("北京哪里买手机", set()),
    ("北京有什么好的理发店", set()),
    ("北京学区房价格", set()),
    ("深圳地铁票价", set()),
    ("重庆火锅推荐", set()),
]


def evaluate(threshold: float, data) -> tuple[int, int]:
    hits = 0
    false_positives = 0
    for _, acceptable, docs in data:
        passed = [doc for doc in docs if doc.score >= threshold]
        if acceptable:
            hits += 1 if any(doc.card.id in acceptable for doc in passed) else 0
        else:
            false_positives += 1 if passed else 0
    return hits, false_positives


def main() -> None:
    cards = load_cards(ROOT / "data" / "knowledge" / "beijing.json", verified_only=True)
    retriever = Retriever(KnowledgeIndex.build(cards, cache_dir=ROOT / ".cache" / "rag"))
    print(f"cards={len(cards)}  cases={len(CASES)}\n")

    # 先不做阈值过滤，拿原始 top4
    data = []
    for query, acceptable in CASES:
        docs = retriever.search([query], city=None, top_k=4, threshold=0.0)
        data.append((query, acceptable, docs))

    positives = [docs[0].score for _, acceptable, docs in data if acceptable and docs]
    negatives = [docs[0].score for _, acceptable, docs in data if not acceptable and docs]
    print(f"正样本 top1: min={min(positives):.3f} max={max(positives):.3f} "
          f"mean={sum(positives) / len(positives):.3f}")
    print(f"负样本 top1: min={min(negatives):.3f} max={max(negatives):.3f} "
          f"mean={sum(negatives) / len(negatives):.3f}\n")

    print(f"{'阈值':>6} {'hit@4':>8} {'误放':>6} {'准确率':>8}")
    best = None
    for step in range(45, 76):
        threshold = step / 100
        hits, fps = evaluate(threshold, data)
        accuracy = (hits + (10 - fps)) / len(CASES)
        if best is None or accuracy > best[1]:
            best = (threshold, accuracy, hits, fps)
        if step % 5 == 0:
            print(f"{threshold:>6.2f} {hits:>5}/20 {fps:>4}/10 {accuracy:>8.2%}")

    threshold, accuracy, hits, fps = best
    print(f"\n最佳阈值 = {threshold:.2f}  准确率={accuracy:.2%}  hit@4={hits}/20  误放={fps}/10")

    print("\n未命中的正样本：")
    for query, acceptable, docs in data:
        if acceptable and not any(doc.card.id in acceptable for doc in docs if doc.score >= threshold):
            top = [(d.card.id, round(d.score, 3)) for d in docs]
            print(f"  {query:<22} 期望 {sorted(acceptable)}  实际 {top}")

    # ---- 周一冲突校验 ----
    print("\n" + "=" * 60)
    print("周一闭馆冲突校验")
    print("=" * 60)
    references = [
        {"id": "bj-001", "title": "故宫周一闭馆",
         "text": "故宫博物院除法定节假日外，周一全天闭馆。旺季 8:30-17:00，16:00 停止入场。"}
    ]
    bad_day = DayPlan(
        date="2026-11-23",           # 周一
        day_index=0,
        description="故宫一日游",
        transportation="公共交通",
        accommodation="经济型酒店",
        hotel=Hotel(name="北京饭店"),
        attractions=[
            Attraction(name="故宫博物院", address="景山前街4号",
                       location=Location(longitude=116.397029, latitude=39.917839),
                       visit_duration=180, description="明清皇宫", category="历史")
        ],
        meals=[Meal(type="breakfast", name="早餐"), Meal(type="lunch", name="午餐"), Meal(type="dinner", name="晚餐")],
    )
    bad_plan = TripPlan(city="北京", start_date="2026-11-23", end_date="2026-11-23",
                        days=[bad_day], weather_info=[], overall_suggestions="")
    print("把故宫排在 2026-11-23（周一）:")
    print("  ->", audit_closure_conflicts(bad_plan, references) or "未发现冲突")

    good_day = bad_day.model_copy(update={"date": "2026-11-22"})   # 周日
    good_plan = bad_plan.model_copy(update={"days": [good_day], "start_date": "2026-11-22", "end_date": "2026-11-22"})
    print("把故宫排在 2026-11-22（周日）:")
    print("  ->", audit_closure_conflicts(good_plan, references) or "未发现冲突")


if __name__ == "__main__":
    main()
