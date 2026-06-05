import json
import logging
import os
from typing import List

from sqlalchemy import text

logger = logging.getLogger(__name__)

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    logger.warning("sentence-transformers 未安装，向量嵌入功能不可用")
    SentenceTransformer = None

from app.database import get_connection

_model = None


def get_model():
    global _model
    if SentenceTransformer is None:
        raise RuntimeError("sentence-transformers 未安装，请执行 pip install sentence-transformers")
    if _model is None:
        # Use offline mode — model must be cached locally
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        _model = SentenceTransformer("shibing624/text2vec-base-chinese")
    return _model


def embed_texts(texts: List[str]) -> List[List[float]]:
    model = get_model()
    vecs = model.encode(texts, normalize_embeddings=True)
    return [v.tolist() for v in vecs]
