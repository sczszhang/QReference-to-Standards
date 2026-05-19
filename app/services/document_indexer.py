import logging
from pathlib import Path
from typing import List, Optional

from app import config

logger = logging.getLogger(__name__)


class QmdResult:
    def __init__(self, document_id: str, text: str, score: float, metadata: dict):
        self.document_id = document_id
        self.text = text
        self.score = score
        self.metadata = metadata


class DocumentIndexer:
    """QMD-Py 索引封装，单例模式。"""

    _instance = None

    def __new__(cls, db_path: Path = None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, db_path: Path = None):
        if self._initialized:
            return
        if db_path is None:
            db_path = config.QMD_INDEX_PATH
        self.db_path = db_path
        self._client = None
        self._collection = None
        self._initialized = True

    def _ensure_client(self):
        if self._client is None:
            from qmd import connect
            self._client = connect(str(self.db_path))
            self._collection = self._client.collection("standards")
        return self._client, self._collection

    def index_document(self, code: str, md_path: Path, metadata: dict = None):
        """将 Markdown 文件加入 QMD 索引。"""
        try:
            client, collection = self._ensure_client()
            markdown = md_path.read_text(encoding="utf-8")
            meta = metadata or {}
            meta["code"] = code

            collection.add_document(
                document_id=code,
                markdown=markdown,
                metadata=meta
            )
            logger.info("Indexed document %s", code)
        except Exception:
            logger.exception("Failed to index document %s", code)
            raise

    def search(self, query: str, top_k: int = 10, rerank: bool = True) -> List[QmdResult]:
        """混合搜索。"""
        try:
            client, collection = self._ensure_client()
            results = collection.hybrid_search(query, top_k=top_k, rerank=rerank)

            qmd_results = []
            for r in results:
                qmd_results.append(QmdResult(
                    document_id=r.chunk_ref.document_id,
                    text=r.text,
                    score=r.score,
                    metadata=getattr(r, 'metadata', {})
                ))
            return qmd_results
        except Exception:
            logger.exception("QMD search failed for query: %s", query)
            return []

    def remove_document(self, code: str):
        """从索引中移除规范。"""
        try:
            client, collection = self._ensure_client()
            collection.delete_document(code)
            logger.info("Removed document %s from index", code)
        except Exception:
            logger.exception("Failed to remove document %s", code)

    def close(self):
        if self._client:
            self._client.close()
            self._client = None
            self._collection = None
