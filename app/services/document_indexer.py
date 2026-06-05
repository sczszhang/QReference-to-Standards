import logging
import sqlite3
import time
from pathlib import Path
from typing import List, Optional

from app import config

# Patch QMD to use locally downloaded Qwen3-Embedding model (must be before qmd import)
from app.services.qmd_patch import patch_qmd_embedder
patch_qmd_embedder()

logger = logging.getLogger(__name__)

DEFAULT_DOC_TYPE = "规范"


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

    def _with_retry(self, fn, *args, max_retries=5, delay=0.5, **kwargs):
        """Execute fn with retry on SQLite locking errors."""
        for attempt in range(max_retries):
            try:
                return fn(*args, **kwargs)
            except sqlite3.OperationalError as e:
                if "locked" in str(e) and attempt < max_retries - 1:
                    time.sleep(delay * (attempt + 1))
                    continue
                raise
        return None  # unreachable

    def _ensure_client(self):
        if self._client is None:
            from qmd import connect
            self._client = connect(str(self.db_path))
            self._collection = self._client.collection("standards")
        return self._client, self._collection

    def index_document(self, code: str, md_path: Path, metadata: dict = None, doc_type: str = DEFAULT_DOC_TYPE):
        """将 Markdown 文件加入 QMD 索引。"""
        try:
            client, collection = self._ensure_client()
            markdown = md_path.read_text(encoding="utf-8")
            meta = metadata or {}
            meta["code"] = code
            meta["doc_type"] = doc_type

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

    def remove_documents_by_prefix(self, prefix: str) -> int:
        """按 document_id 前缀批量删除索引。返回删除数量。"""
        try:
            client, collection = self._ensure_client()
            doc_ids = collection.list_documents()
            matched = [did for did in doc_ids if did == prefix or did.startswith(f"{prefix}__")]
            for did in matched:
                collection.delete_document(did)
            logger.info("Removed %d documents with prefix %s", len(matched), prefix)
            return len(matched)
        except Exception:
            logger.exception("Failed to remove documents with prefix %s", prefix)
            return 0

    def index_chunks(self, chunks: List[dict], doc_code: str, doc_type: str = DEFAULT_DOC_TYPE):
        """将 chunk 列表批量加入 QMD 索引。每个 chunk 作为独立 QMD document。"""
        try:
            client, collection = self._ensure_client()
            for chunk in chunks:
                doc_id = f"{doc_code}__{chunk['chunk_id']}"
                self._with_retry(collection.add_document,
                    document_id=doc_id,
                    markdown=chunk["text"],
                    metadata={
                        "doc_code": doc_code,
                        "doc_type": doc_type,
                        "chunk_id": chunk["chunk_id"],
                        "clause_number": chunk.get("clause_number", ""),
                        "clause_title": chunk.get("clause_title", ""),
                        "section_path": chunk.get("section_path", ""),
                        "chapter_title": chunk.get("chapter_title", ""),
                        "chunk_index": chunk["chunk_index"],
                        "total_chunks": chunk["total_chunks"],
                        "page_number": chunk.get("page_number"),
                    }
                )
            logger.info("Indexed %d chunks for %s", len(chunks), doc_code)
        except Exception:
            logger.exception("Failed to index chunks for %s", doc_code)
            raise

    def search_chunks(self, query: str, top_k: int = 10) -> List[dict]:
        """混合搜索，返回 chunk 级别的结果。"""
        import re as _re
        # Sanitize query for FTS5: remove characters that cause syntax errors
        safe_query = _re.sub(r'[?*"\-+#:]', ' ', query)
        safe_query = _re.sub(r'\b(AND|OR|NOT)\b', ' ', safe_query, flags=_re.IGNORECASE)
        safe_query = ' '.join(safe_query.split())  # normalize whitespace
        if not safe_query:
            # remove FTS5 metacharacters from original as last resort
            safe_query = _re.sub(r'[?*"\-+#:()^]', ' ', query).strip() or query

        try:
            client, collection = self._ensure_client()
            try:
                results = collection.hybrid_search(safe_query, top_k=top_k, rerank=True)
            except Exception:
                # Fallback: reranker model may not be available
                results = collection.hybrid_search(safe_query, top_k=top_k, rerank=False)

            chunks = []
            for r in results:
                meta = getattr(r, "metadata", {}) or {}
                # QMD document_id format: "{doc_code}__{chunk_id}"
                doc_id = r.chunk_ref.document_id if hasattr(r, "chunk_ref") else ""
                doc_code = meta.get("doc_code", "")
                chunk_id = meta.get("chunk_id", "")
                if not chunk_id and "__" in doc_id:
                    chunk_id = doc_id.split("__", 1)[1]

                chunks.append({
                    "chunk_id": chunk_id,
                    "doc_code": doc_code,
                    "doc_type": meta.get("doc_type", DEFAULT_DOC_TYPE),
                    "clause_number": meta.get("clause_number", ""),
                    "clause_title": meta.get("clause_title", ""),
                    "section_path": meta.get("section_path", ""),
                    "chapter_title": meta.get("chapter_title", ""),
                    "text": r.text,
                    "score": r.score,
                    "chunk_index": meta.get("chunk_index", 0),
                    "total_chunks": meta.get("total_chunks", 1),
                    "page_number": meta.get("page_number"),
                })
            return chunks
        except Exception:
            logger.exception("QMD chunk search failed for query: %s", query)
            return []

    def search_by_type(self, query: str, doc_type: str, top_k: int = 10) -> List[dict]:
        """Search chunks/documents filtered by type. Post-filters QMD results by metadata."""
        if not doc_type:
            raise ValueError("doc_type must be a non-empty string")
        results = self.search_chunks(query, top_k=top_k * 3)
        filtered = [r for r in results if r.get("doc_type", DEFAULT_DOC_TYPE) == doc_type]
        if filtered:
            return filtered[:top_k]
        # Fallback: search full documents
        doc_results = self.search(query, top_k=top_k * 3)
        filtered_docs = [{
            "doc_code": r.document_id,
            "text": r.text,
            "score": r.score,
            "doc_type": r.metadata.get("doc_type", DEFAULT_DOC_TYPE),
        } for r in doc_results if r.metadata.get("doc_type") == doc_type]
        return filtered_docs[:top_k]

    def remove_document_chunks(self, doc_code: str) -> int:
        """移除某文档的所有 chunk 索引。返回删除数量。"""
        try:
            client, collection = self._ensure_client()
            doc_ids = collection.list_documents()
            prefix = f"{doc_code}__"
            matched = [did for did in doc_ids if did.startswith(prefix)]
            for did in matched:
                self._with_retry(collection.delete_document, did)
            logger.info("Removed %d chunks for %s", len(matched), doc_code)
            return len(matched)
        except Exception:
            logger.exception("Failed to remove chunks for %s", doc_code)
            return 0

    def close(self):
        if self._client:
            self._client.close()
            self._client = None
            self._collection = None
