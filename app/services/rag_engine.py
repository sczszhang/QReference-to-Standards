import json
import logging
import re
from typing import List

from app.services.document_indexer import DocumentIndexer
from app.services.context_builder import ContextBuilder
from app.services.query_enhancer import QueryEnhancer
from app.database import get_connection
from sqlalchemy import text
from app import config

logger = logging.getLogger(__name__)


class RagEngine:
    """检索增强生成引擎 — 基于 QMD chunk 索引。"""

    def __init__(self):
        self.indexer = DocumentIndexer()
        self.context_builder = ContextBuilder(
            max_prev_chunks=1, max_next_chunks=1, include_parent_summary=True
        )
        self.query_enhancer = QueryEnhancer(use_hyde=False)

    def ask(self, query: str, context_chunks: int = 5) -> dict:
        """RAG 问答流程。"""
        # Query expansion
        queries = self.query_enhancer.expand(query)

        all_sources = []
        seen_chunks = set()
        for q in queries:
            sources = self._chunk_search(q, top_k=context_chunks)
            for s in sources:
                cid = s.get("chunk_id", "")
                if cid and cid not in seen_chunks:
                    seen_chunks.add(cid)
                    all_sources.append(s)

        # Sort by score and take top_k
        all_sources.sort(key=lambda x: -x.get("score", 0))
        sources = all_sources[:context_chunks]

        if not sources:
            return {
                "question": query,
                "answer": "未找到相关规范条款，请尝试使用更具体的关键词。",
                "sources": [],
                "referenced_assets": [],
            }

        # Load metadata for context expansion
        sources = self._load_chunk_metadata(sources)

        # Expand context
        expanded = self.context_builder.expand(sources)

        context_parts = []
        for s in expanded:
            header = f"[来源: {s['doc_code']}"
            if s.get("clause_number"):
                header += f" 第 {s['clause_number']} 条"
            if s.get("total_chunks", 1) > 1:
                header += f" (第 {s.get('chunk_index', 0)+1}/{s.get('total_chunks', 1)} 段)"
            header += f"] {s.get('clause_title', '')}\n"
            context_parts.append(f"{header}{s['content']}\n")

        context = "\n---\n".join(context_parts)
        answer = self._call_llm(query, context)

        return {
            "question": query,
            "answer": answer,
            "sources": sources,
            "referenced_assets": [],
        }

    def _chunk_search(self, query: str, top_k: int = 5) -> list:
        """QMD chunk 搜索。"""
        chunks = self.indexer.search_chunks(query, top_k=top_k)
        if not chunks:
            return []

        results = []
        for c in chunks:
            results.append({
                "chunk_id": c.get("chunk_id", ""),
                "doc_id": None,
                "doc_code": c.get("doc_code", ""),
                "clause_number": c.get("clause_number", ""),
                "clause_title": c.get("clause_title", ""),
                "section_path": c.get("section_path", ""),
                "chapter_title": c.get("chapter_title", ""),
                "content": (c.get("text", "") or "")[:2000],
                "raw_text": c.get("text", ""),
                "score": round(c.get("score", 0), 4),
                "chunk_index": c.get("chunk_index", 0),
                "total_chunks": c.get("total_chunks", 1),
                "_meta": {},
            })
        return results

    def _load_chunk_metadata(self, sources: list) -> list:
        """从 MySQL chunks 表加载前后 chunk 引用等元数据。"""
        chunk_ids = [s["chunk_id"] for s in sources if s.get("chunk_id")]
        if not chunk_ids:
            return sources

        conn = get_connection()
        try:
            placeholders = ", ".join(f":id_{i}" for i in range(len(chunk_ids)))
            rows = conn.execute(
                text(
                    f"""SELECT chunk_id, doc_id, chunk_index, total_chunks, metadata_json
                        FROM chunks WHERE chunk_id IN ({placeholders})"""
                ),
                {f"id_{i}": cid for i, cid in enumerate(chunk_ids)},
            ).fetchall()

            row_map = {r.chunk_id: r for r in rows}

            for s in sources:
                row = row_map.get(s["chunk_id"])
                if row:
                    s["doc_id"] = row.doc_id
                    s["chunk_index"] = row.chunk_index
                    s["total_chunks"] = row.total_chunks
                    meta = json.loads(row.metadata_json or "{}")
                    s["section_path"] = meta.get("section_path", "")
                    s["chapter_title"] = meta.get("chapter_title", "")
                    s["_meta"] = {
                        "prev_chunk_id": meta.get("prev_chunk_id"),
                        "next_chunk_id": meta.get("next_chunk_id"),
                    }
            return sources
        finally:
            conn.close()

    def _call_llm(self, question: str, context: str) -> str:
        if not config.DEEPSEEK_API_KEY:
            return "[AI 总结功能未配置，仅展示检索结果]"

        try:
            import requests
            prompt = f"""你是一个测绘地理信息领域的专业助手。请根据以下规范条款回答用户问题。
如果条款中包含表格数据，请完整引用表格内容。

相关规范条款：
---
{context}
---

用户问题：{question}

请给出准确、专业的回答，并标注来源规范编号和条款号。"""

            response = requests.post(
                f"{config.DEEPSEEK_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {config.DEEPSEEK_API_KEY}"},
                json={
                    "model": config.DEEPSEEK_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.3,
                },
                timeout=60,
            )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"]
        except Exception:
            logger.exception("LLM call failed")
            return "[AI 回答生成失败，请参考下方来源条款]"
