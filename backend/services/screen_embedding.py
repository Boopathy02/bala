from __future__ import annotations

from pathlib import Path
from typing import List, Sequence

from PIL import Image
from sentence_transformers import SentenceTransformer

_MODEL: SentenceTransformer | None = None


def _get_model() -> SentenceTransformer:
    global _MODEL
    if _MODEL is None:
        _MODEL = SentenceTransformer("clip-ViT-B-32")
    return _MODEL


def embed_images(image_paths: Sequence[Path]) -> List[List[float]]:
    if not image_paths:
        return []

    model = _get_model()
    images = []
    for path in image_paths:
        try:
            images.append(Image.open(path).convert("RGB"))
        except Exception:
            images.append(None)

    fallback = Image.new("RGB", (224, 224), color=(255, 255, 255))
    images = [img if img is not None else fallback for img in images]

    embeddings = model.encode(images, normalize_embeddings=True)
    return [vec.tolist() for vec in embeddings]
