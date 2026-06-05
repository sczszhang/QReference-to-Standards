"""批量重建所有文档的 chunks 和 QMD 索引。

用法: python scripts/rebuild_all_chunks.py [doc_id ...]
  不传参数则处理所有有 clauses 但无 chunks 的文档。
"""
import os
import sys
import json
import logging

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text
from app.database import get_connection
from app.services.ocr_pipeline import normalize_code
from app.services.chunker import DocumentChunker, TextChunker
from app.services.document_indexer import DocumentIndexer

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("rebuild_chunks")


def rebuild_doc(doc_id: int) -> dict:
    conn = get_connection()
    try:
        # 获取文档信息和 clauses
        doc_row = conn.execute(
            text("SELECT code, code_normalized, doc_type FROM documents WHERE id = :id"),
            {"id": doc_id}
        ).fetchone()
        if not doc_row:
            logger.warning("Doc %d not found", doc_id)
            return {"status": "not_found"}

        doc_code = doc_row.code_normalized or normalize_code(doc_row.code or f"DOC-{doc_id}")
        doc_type = doc_row.doc_type or "规范"

        clause_rows = conn.execute(
            text("""SELECT id, clause_number, clause_title, content, content_text,
                           page_number, chapter_title
                    FROM clauses WHERE doc_id = :doc_id"""),
            {"doc_id": doc_id}
        ).fetchall()
        if not clause_rows:
            logger.info("Doc %d: no clauses, skipping", doc_id)
            return {"status": "no_clauses"}

        # 清理旧 chunks
        conn.execute(text("DELETE FROM chunks WHERE doc_id = :id"), {"id": doc_id})
        conn.commit()

        # 清理 QMD 旧索引
        try:
            indexer = DocumentIndexer()
            indexer.remove_document_chunks(doc_code)
        except Exception as e:
            logger.warning("Doc %d: failed to remove old QMD chunks: %s", doc_id, e)

        # 转换为 segments 格式
        segments = []
        clause_id_map = {}
        for r in clause_rows:
            cn = r.clause_number or ""
            parts = cn.split(".") if cn else []
            ct = "0" if len(parts) <= 1 else ".".join(parts[:-1])
            content = r.content_text or r.content or ""
            segments.append({
                "clause_number": cn,
                "clause_title": r.clause_title or "",
                "title": f"{cn} {r.clause_title or ''}".strip(),
                "content": content,
                "page_number": r.page_number or 0,
                "section_path": ct,
                "chapter_title": ct,
            })
            clause_id_map[cn] = r.id

        # 分块
        chunker = DocumentChunker(TextChunker(chunk_size=400, chunk_overlap=100))
        chunks = chunker.chunk_document(segments, doc_id, doc_code, doc_type=doc_type)

        # 插入 chunks
        for chunk in chunks:
            clause_number = chunk.get("clause_number") or ""
            # merged chunk 可能包含多个 clause_number，用 primary_clause 匹配数据库
            primary = chunk.get("primary_clause") or clause_number.split("~")[0]
            cid = clause_id_map.get(primary)

            conn.execute(
                text("""INSERT INTO chunks
                    (chunk_id, clause_id, doc_id, chunk_index, total_chunks, text, metadata_json)
                    VALUES (:chunk_id, :clause_id, :doc_id, :chunk_index, :total_chunks, :text, :metadata)"""),
                {
                    "chunk_id": chunk["chunk_id"],
                    "clause_id": cid,
                    "doc_id": doc_id,
                    "chunk_index": chunk["chunk_index"],
                    "total_chunks": chunk["total_chunks"],
                    "text": chunk["text"],
                    "metadata": json.dumps({
                        "clause_number": chunk["clause_number"],
                        "clause_title": chunk["clause_title"],
                        "section_path": chunk["section_path"],
                        "chapter_title": chunk["chapter_title"],
                        "page_number": chunk["page_number"],
                        "prev_chunk_id": chunk.get("prev_chunk_id"),
                        "next_chunk_id": chunk.get("next_chunk_id"),
                        "chunk_type": chunk.get("chunk_type"),
                        "primary_clause": chunk.get("primary_clause"),
                        "clause_numbers": chunk.get("clause_numbers"),
                        "parent_clause": chunk.get("parent_clause"),
                        "related_clauses": chunk.get("related_clauses"),
                        "split_index": chunk.get("split_index"),
                        "total_splits": chunk.get("total_splits"),
                    }, ensure_ascii=False),
                }
            )
        conn.commit()

        # QMD 索引
        if chunks:
            try:
                indexer.index_chunks(chunks, doc_code, doc_type)
            except Exception as e:
                logger.error("Doc %d: QMD index failed: %s", doc_id, e)
                return {"status": "qmd_failed", "clauses": len(segments), "chunks": len(chunks)}

        logger.info("Doc %d (%s): %d clauses → %d chunks, QMD indexed",
                    doc_id, doc_code, len(segments), len(chunks))
        return {"status": "ok", "clauses": len(segments), "chunks": len(chunks)}

    except Exception as e:
        logger.exception("Doc %d: rebuild failed", doc_id)
        return {"status": "error", "error": str(e)}
    finally:
        conn.close()


def main():
    force_all = "--all" in sys.argv
    if force_all:
        sys.argv.remove("--all")

    if len(sys.argv) > 1:
        doc_ids = [int(x) for x in sys.argv[1:]]
    else:
        conn = get_connection()
        if force_all:
            rows = conn.execute(text("""
                SELECT DISTINCT d.id FROM documents d
                WHERE (SELECT COUNT(*) FROM clauses c WHERE c.doc_id = d.id) > 0
                ORDER BY d.id
            """)).fetchall()
        else:
            rows = conn.execute(text("""
                SELECT d.id FROM documents d
                WHERE (SELECT COUNT(*) FROM clauses c WHERE c.doc_id = d.id) > 0
                  AND (SELECT COUNT(*) FROM chunks ch WHERE ch.doc_id = d.id) = 0
                ORDER BY d.id
            """)).fetchall()
        conn.close()
        doc_ids = [r.id for r in rows]

    logger.info("待处理文档数: %d", len(doc_ids))
    if not doc_ids:
        print("所有文档已是最新，无需重建。")
        return

    ok = 0
    failed = 0
    total_chunks = 0

    for doc_id in doc_ids:
        result = rebuild_doc(doc_id)
        if result.get("status") == "ok":
            ok += 1
            total_chunks += result.get("chunks", 0)
        else:
            failed += 1
            logger.error("Doc %d: %s", doc_id, result)

    logger.info("完成: %d 成功, %d 失败, 共 %d chunks", ok, failed, total_chunks)


if __name__ == "__main__":
    main()
