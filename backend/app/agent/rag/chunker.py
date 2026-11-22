"""切分：通用实现 + 超长保护。

本项目 50 条卡片是 56~92 字，天然是理想 chunk，所以这里主要起"安全网"作用：
  * 卡片超长时按句切分
  * 单句仍超长时硬切（保底，避免超出模型 512 token 限制）
"""

import re

DEFAULT_MAX_CHARS = 300
DEFAULT_OVERLAP = 60

_SENTENCE_END = re.compile(r"(?<=[。！？；!?;])")


def split_text(text: str, max_chars: int = DEFAULT_MAX_CHARS, overlap: int = DEFAULT_OVERLAP) -> list[str]:
    """把长文本切成不超过 max_chars 的块，块之间保留 overlap 个字符的重叠。"""

    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    current = ""

    for sentence in (part.strip() for part in _SENTENCE_END.split(text) if part.strip()):
        # 单句就超长：先落盘当前块，再硬切
        if len(sentence) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            step = max(1, max_chars - overlap)
            for start in range(0, len(sentence), step):
                chunks.append(sentence[start : start + max_chars])
            continue

        if current and len(current) + len(sentence) > max_chars:
            chunks.append(current)
            current = current[-overlap:] if overlap > 0 else ""

        current += sentence

    if current:
        chunks.append(current)

    return chunks
