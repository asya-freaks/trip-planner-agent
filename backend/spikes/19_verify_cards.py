"""一次性数据迁移：按你的核对结果更新 2 条文案 + 全部置 verified + 规范化 source。"""

import json
from pathlib import Path

PATH = Path("data/knowledge/beijing.json")

NEW_TEXTS = {
    "bj-001": (
        "故宫博物院除法定节假日外，周一全天闭馆。"
        "旺季（4月1日至10月31日）8:30-17:00，16:00 停止入场；"
        "淡季（11月1日至次年3月31日）8:30-16:30，15:30 停止入场。"
    ),
    "bj-006": (
        "天安门广场升旗与日出同步：夏季约 4:45-5:15，冬季约 7:00-7:30，"
        "出发前一天查当日升旗时间。看升旗需很早到场占位，且需提前预约广场参观。"
    ),
}

SOURCE_MAP = {
    "待核对（官方公告）": "官方公告 / 核对于2026-11",
    "待核对（公开资料）": "公开资料 / 核对于2026-11",
    "待核对（公开规定）": "公开规定 / 核对于2026-11",
    "待核对（官方资料）": "官方资料 / 核对于2026-11",
}


def main() -> None:
    data = json.loads(PATH.read_text(encoding="utf-8"))
    updated = 0
    for card in data["cards"]:
        if card["id"] in NEW_TEXTS:
            card["text"] = NEW_TEXTS[card["id"]]
            updated += 1
        card["verified"] = True
        card["source"] = SOURCE_MAP.get(card["source"], card["source"])

    data["note"] = (
        "全部卡片已于 2026-11 人工核对，verified=true，可进入检索池。"
        "source 格式：来源类型 / 核对时间。"
    )
    PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    cards = data["cards"]
    print(f"文案更新: {updated} 条")
    print(f"verified=true: {sum(1 for c in cards if c['verified'])}/{len(cards)}")
    print("source 种类:", sorted({c["source"] for c in cards}))
    for card_id in ("bj-001", "bj-006"):
        card = next(c for c in cards if c["id"] == card_id)
        print(f"{card_id}: {card['text']}")


if __name__ == "__main__":
    main()
