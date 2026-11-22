"""向量索引：构建（含归一化）+ 内容寻址缓存。

缓存 key = sha1(模型名 + 所有卡片 id + 所有正文)。
任何一条卡片改动，key 就变，自动重建；不需要手动清缓存，也不会读到过期索引。
"""

import hashlib
import json
from pathlib import Path

import numpy as np

MODEL_NAME = "BAAI/bge-small-zh-v1.5"


def _load_model():
    # 延迟导入：mock 模式的测试不需要 fastembed，也不该为它付启动成本
    from fastembed import TextEmbedding

    return TextEmbedding(model_name=MODEL_NAME)


def _fingerprint(cards) -> str:
    payload = "|".join(
        [MODEL_NAME] + [card.id for card in cards] + [f"{card.title}：{card.text}" for card in cards]
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _normalize(matrix: np.ndarray) -> np.ndarray:
    """按行归一化：除以每行的长度。keepdims 保持 (N,1) 以便广播。"""

    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.maximum(norms, 1e-12)


class KnowledgeIndex:
    def __init__(self, cards, vectors: np.ndarray, model) -> None:
        self.cards = cards
        self.vectors = vectors      # (N, 512)，已归一化
        self.model = model          # 查询编码复用同一个模型

    def __len__(self) -> int:
        return len(self.cards)

    @classmethod
    def build(cls, cards, cache_dir: Path | str | None = None) -> "KnowledgeIndex":
        if not cards:
            raise ValueError("知识库为空：检查 verified 过滤条件")

        model = _load_model()
        texts = [f"{card.title}：{card.text}" for card in cards]
        fingerprint = _fingerprint(cards)

        if cache_dir is not None:
            cache_dir = Path(cache_dir)
            vector_path = cache_dir / f"{fingerprint}.npy"
            if vector_path.exists():
                vectors = np.load(vector_path)
                if vectors.shape == (len(cards), 512):
                    return cls(cards, vectors, model)

        vectors = np.asarray(list(model.embed(texts)), dtype=np.float32)
        vectors = _normalize(vectors)

        if cache_dir is not None:
            cache_dir.mkdir(parents=True, exist_ok=True)
            np.save(cache_dir / f"{fingerprint}.npy", vectors)
            (cache_dir / f"{fingerprint}.json").write_text(
                json.dumps({"model": MODEL_NAME, "ids": [card.id for card in cards]}, ensure_ascii=False),
                encoding="utf-8",
            )

        return cls(cards, vectors, model)

    def encode_query(self, text: str) -> np.ndarray:
        vector = np.asarray(list(self.model.embed([text]))[0], dtype=np.float32)
        norm = float(np.linalg.norm(vector))
        return vector / max(norm, 1e-12)

    def scores(self, query_vector: np.ndarray) -> np.ndarray:
        """矩阵 × 向量：一次算出所有卡片与 query 的余弦相似度。"""

        return self.vectors @ query_vector
