"""加载知识库：校验字段、过滤 verified、过滤城市。

「只有 verified=true 才进检索池」这条规则落在这里，而不是散落在检索代码里。
"""

import json
from dataclasses import dataclass
from pathlib import Path

REQUIRED_FIELDS = ("id", "city", "topic", "title", "text", "tags", "source", "verified")


@dataclass(frozen=True)
class Card:
    id: str
    city: str
    topic: str
    title: str
    text: str
    tags: tuple[str, ...]
    source: str


def load_cards(
    path: Path | str,
    city: str | None = None,
    verified_only: bool = True,
) -> list[Card]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))

    cards: list[Card] = []
    seen: set[str] = set()

    for raw in data.get("cards", []):
        missing = [field for field in REQUIRED_FIELDS if field not in raw]
        if missing:
            raise ValueError(f"卡片 {raw.get('id', '?')} 缺字段：{missing}")

        if raw["id"] in seen:
            raise ValueError(f"卡片 id 重复：{raw['id']}")
        seen.add(raw["id"])

        if verified_only and not raw["verified"]:
            continue
        if city is not None and raw["city"] != city:
            continue

        cards.append(
            Card(
                id=raw["id"],
                city=raw["city"],
                topic=raw["topic"],
                title=raw["title"],
                text=raw["text"],
                tags=tuple(raw.get("tags") or ()),
                source=raw["source"],
            )
        )

    return cards
