import json
import logging
from typing import List, Dict, Optional
from sqlalchemy import text
from app.database import get_connection

logger = logging.getLogger(__name__)


class ContextBuilder:
    """为检索到的 chunk 扩展上下文：前后相邻 chunk + 父章节总述。"""

    def __init__(
        self,
        max_prev_chunks: int = 1,
        max_next_chunks: int = 1,
        include_parent_summary: bool = True,
    ):
        self.max_prev_chunks = max_prev_chunks
        self.max_next_chunks = max_next_chunks
        self.include_parent_summary = include_parent_summary

    def expand(self, chunks: List[dict]) -> List[dict]:
        """
        对检索到的每个 chunk 扩展上下文。

        1. 前后相邻 chunk 扩展（同条款内）
        2. 父章节总述附加

        返回新列表，每个元素的 "content" 被替换为扩展后的完整上下文。
        """
        if not chunks:
            return chunks

        # 收集需要查询的 chunk_id（当前 + 前后邻居）
        needed_ids = set()
        for c in chunks:
            needed_ids.add(c["chunk_id"])
            meta = c.get("_meta") or {}
            if meta.get("prev_chunk_id"):
                needed_ids.add(meta["prev_chunk_id"])
            if meta.get("next_chunk_id"):
                needed_ids.add(meta["next_chunk_id"])

        # 批量查询
        chunk_map = self._fetch_chunks_by_id(needed_ids)

        expanded = []
        for c in chunks:
            enriched = dict(c)
            meta = c.get("_meta") or {}

            # 构建上下文窗口
            window_parts = []

            # 前向 chunks
            prev_ids = self._collect_neighbor_ids(
                c["chunk_id"], meta.get("prev_chunk_id"), "prev", chunk_map
            )
            for prev_id in prev_ids:
                prev = chunk_map.get(prev_id)
                if prev:
                    window_parts.append(("prev", prev["text"]))

            # 当前 chunk
            window_parts.append(("curr", c.get("raw_text", c.get("content", ""))))

            # 后向 chunks
            next_ids = self._collect_neighbor_ids(
                c["chunk_id"], meta.get("next_chunk_id"), "next", chunk_map
            )
            for next_id in next_ids:
                nxt = chunk_map.get(next_id)
                if nxt:
                    window_parts.append(("next", nxt["text"]))

            # 拼接
            parts = []
            for direction, text in window_parts:
                prefix = ""
                if direction == "prev":
                    prefix = "[上文] "
                elif direction == "next":
                    prefix = "[下文] "
                parts.append(f"{prefix}{text}")

            enriched["content"] = "\n\n".join(parts)

            # 父章节总述
            if self.include_parent_summary and c.get("section_path"):
                parent = self._find_parent_summary(c)
                if parent:
                    enriched["parent_summary"] = (
                        f"[章节总述] {parent.get('clause_title', '')}\n"
                        f"{parent.get('text', '')[:500]}"
                    )
                    enriched["content"] = (
                        enriched["parent_summary"] + "\n\n---\n\n" + enriched["content"]
                    )

            expanded.append(enriched)

        return expanded

    def _collect_neighbor_ids(
        self,
        start_id: str,
        first_neighbor_id: Optional[str],
        direction: str,
        chunk_map: Dict[str, dict],
    ) -> List[str]:
        """收集指定方向的相邻 chunk ID，最多 max_prev/max_next 个。"""
        max_steps = (
            self.max_prev_chunks if direction == "prev" else self.max_next_chunks
        )
        result = []
        current_id = first_neighbor_id
        steps = 0
        while current_id and steps < max_steps:
            result.append(current_id)
            neighbor = chunk_map.get(current_id)
            if not neighbor:
                break
            current_id = neighbor.get(
                "prev_chunk_id" if direction == "prev" else "next_chunk_id"
            )
            steps += 1
        # prev 需要反转顺序
        if direction == "prev":
            result.reverse()
        return result

    def _fetch_chunks_by_id(self, chunk_ids: set) -> Dict[str, dict]:
        if not chunk_ids:
            return {}

        conn = get_connection()
        try:
            placeholders = ", ".join(f":id_{i}" for i in range(len(chunk_ids)))
            rows = conn.execute(
                text(
                    f"""SELECT chunk_id, text, metadata_json
                        FROM chunks WHERE chunk_id IN ({placeholders})"""
                ),
                {f"id_{i}": cid for i, cid in enumerate(chunk_ids)},
            ).fetchall()

            result = {}
            for r in rows:
                meta = json.loads(r.metadata_json or "{}")
                result[r.chunk_id] = {
                    "chunk_id": r.chunk_id,
                    "text": r.text,
                    "prev_chunk_id": meta.get("prev_chunk_id"),
                    "next_chunk_id": meta.get("next_chunk_id"),
                }
            return result
        finally:
            conn.close()

    def _find_parent_summary(self, chunk: dict) -> Optional[dict]:
        """查找当前 chunk 的父章节总述（取该父章节的第一个 chunk）。"""
        section_path = chunk.get("section_path", "")
        if not section_path:
            return None

        parts = section_path.split("/")
        if len(parts) < 2:
            return None

        # 父章节路径 = 去掉最后一级
        parent_path = "/".join(parts[:-1])
        if not parent_path:
            return None

        conn = get_connection()
        try:
            row = conn.execute(
                text(
                    """SELECT c.text, c.metadata_json
                       FROM chunks c
                       WHERE c.metadata_json LIKE :pattern
                         AND c.chunk_index = 0
                         AND c.doc_id = :doc_id
                       LIMIT 1"""
                ),
                {
                    "pattern": f'%"section_path": "{parent_path}"%',
                    "doc_id": chunk.get("doc_id"),
                },
            ).fetchone()

            if row:
                meta = json.loads(row.metadata_json or "{}")
                return {
                    "text": row.text,
                    "clause_title": meta.get("clause_title", ""),
                }
            return None
        finally:
            conn.close()
