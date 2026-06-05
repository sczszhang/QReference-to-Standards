import json
import logging
import re

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import text

from app.database import get_connection
from app.routers.dependencies import get_current_user
from app.schemas.schemas import SearchRequest
from app.services.document_indexer import DocumentIndexer
from app.services.context_builder import ContextBuilder
from app.services.query_enhancer import QueryEnhancer
from app import config

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/search", tags=["search"])

_SYSTEM_PROMPT = """你是一个测绘地理信息规范法规领域的专业助手。

你的工作流程：
1. 理解用户的问题
2. 基于提供的规范条款，找到最相关的信息
3. 整合成完整、准确、系统的回答

要求：
- 引用来源时标注规范编号和条款号，如「根据《GB 55018-2021》第 5.1.1 条」
- 如果条款中包含表格数据、精度指标等，完整引用
- 如果提供的条款不足以完整回答问题，如实说明
- 语言简洁专业，分条列举核心要求"""


_HTML_TAG_RE = re.compile(r'<[^>]+>')
_WS_RE = re.compile(r'\s+')


def _clean_text(text: str) -> str:
    """Strip HTML tags and normalize whitespace."""
    text = _HTML_TAG_RE.sub('', text)
    text = _WS_RE.sub(' ', text)
    return text.strip()


def _search_chunks(query: str, top_k: int = 20) -> list[dict]:
    """使用 QMD 混合搜索检索 chunk，从 MySQL 补充完整元信息。"""
    indexer = DocumentIndexer()
    qmd_results = indexer.search_chunks(query, top_k=top_k)
    if not qmd_results:
        return []

    # 批量查询 chunks 表补充元信息
    chunk_ids = [r["chunk_id"] for r in qmd_results]
    conn = get_connection()
    try:
        placeholders = ", ".join(f":id_{i}" for i in range(len(chunk_ids)))
        rows = conn.execute(
            text(f"""SELECT c.chunk_id, c.clause_id, c.doc_id, c.chunk_index,
                           c.total_chunks, c.metadata_json,
                           d.title AS doc_title, d.code AS doc_code, d.filename
                    FROM chunks c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.chunk_id IN ({placeholders})"""),
            {f"id_{i}": cid for i, cid in enumerate(chunk_ids)}
        ).fetchall()

        row_map = {r.chunk_id: r for r in rows}

        results = []
        for chunk in qmd_results:
            row = row_map.get(chunk["chunk_id"])
            if not row:
                continue

            meta = json.loads(row.metadata_json or "{}")
            results.append({
                "chunk_id": chunk["chunk_id"],
                "doc_id": row.doc_id,
                "doc_code": chunk.get("doc_code", "") or getattr(row, "doc_code", "") or "",
                "doc_title": getattr(row, "doc_title", "") or "",
                "filename": getattr(row, "filename", "") or "",
                "clause_number": chunk.get("clause_number", "") or meta.get("clause_number", ""),
                "clause_title": chunk.get("clause_title", "") or meta.get("clause_title", ""),
                "section_path": chunk.get("section_path", "") or meta.get("section_path", ""),
                "chapter_title": chunk.get("chapter_title", "") or meta.get("chapter_title", ""),
                "content": _clean_text(chunk["text"])[:2000],
                "raw_text": chunk["text"],
                "score": chunk["score"],
                "page_number": meta.get("page_number"),
                "chunk_index": row.chunk_index,
                "total_chunks": row.total_chunks,
                "_meta": {
                    "prev_chunk_id": meta.get("prev_chunk_id"),
                    "next_chunk_id": meta.get("next_chunk_id"),
                },
            })

        # 批量查询关联图表
        doc_pages = [(r["doc_id"], r["page_number"]) for r in results if r["page_number"]]
        if doc_pages:
            conditions = " OR ".join(
                f"(doc_id = {d} AND page_number = {p})" for d, p in doc_pages
            )
            fig_rows = conn.execute(
                text(f"SELECT id, doc_id, page_number, figure_type, caption FROM figures WHERE {conditions}")
            ).fetchall()
            fig_map: dict[tuple[int, int], list[dict]] = {}
            for fr in fig_rows:
                key = (fr.doc_id, fr.page_number)
                fig_map.setdefault(key, []).append({
                    "id": fr.id,
                    "figure_type": fr.figure_type,
                    "caption": fr.caption or "",
                })
            for r in results:
                key = (r["doc_id"], r["page_number"])
                r["figures"] = fig_map.get(key, [])
        else:
            for r in results:
                r["figures"] = []

        return results
    finally:
        conn.close()


def _build_context(query: str, chunks: list[dict]) -> str:
    """构建 LLM 的上下文。"""
    parts = ["## 相关规范条款\n"]
    for i, c in enumerate(chunks):
        header = f"### {i+1}. {c['doc_code']}"
        if c["clause_number"]:
            header += f" 第{c['clause_number']}条"
        if c["total_chunks"] > 1:
            header += f" (第 {c['chunk_index']+1}/{c['total_chunks']} 段)"
        header += f"\n{c['doc_title']}"
        if c["clause_title"]:
            header += f" — {c['clause_title']}"
        parts.append(f"{header}\n\n{c['content']}\n")
    return "\n".join(parts)


def _stream_llm_answer(query: str, chunks: list[dict]):
    """流式调用 DeepSeek 并逐字 yield 回答内容。"""
    if not config.DEEPSEEK_API_KEY:
        yield ""
        return

    context = _build_context(query, chunks)

    import requests
    try:
        resp = requests.post(
            f"{config.DEEPSEEK_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {config.DEEPSEEK_API_KEY}"},
            json={
                "model": config.DEEPSEEK_MODEL,
                "messages": [
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": f"问题：{query}\n\n{context}"},
                ],
                "temperature": 0.1,
                "max_tokens": 8192,
                "stream": True,
            },
            stream=True,
            timeout=60,
        )
        resp.raise_for_status()

        for line in resp.iter_lines():
            if not line:
                continue
            line = line.decode("utf-8")
            if not line.startswith("data: "):
                continue
            data = line[6:]
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
                content = chunk["choices"][0]["delta"].get("content", "")
                if content:
                    yield content
            except json.JSONDecodeError:
                continue
    except Exception as e:
        logger.exception("LLM stream failed")
        yield ""


def _search_with_expansion(query: str, top_k: int = 20) -> list[dict]:
    """查询扩展后检索，合并去重，按 score 排序。"""
    enhancer = QueryEnhancer(use_hyde=False)  # HyDE 较慢，仅在需要时启用
    queries = enhancer.expand(query)

    all_results = []
    seen_chunks = set()

    for q in queries:
        results = _search_chunks(q, top_k=top_k)
        for r in results:
            cid = r["chunk_id"]
            if cid not in seen_chunks:
                seen_chunks.add(cid)
                # 保留原始 query 的最高 score
                all_results.append(r)
            # 如果已存在，保留更高 score
            else:
                for existing in all_results:
                    if existing["chunk_id"] == cid and r["score"] > existing["score"]:
                        existing["score"] = r["score"]
                        break

    all_results.sort(key=lambda x: -x["score"])
    return all_results


@router.post("")
def search(req: SearchRequest, user: dict = Depends(get_current_user)):
    if not req.query.strip():
        return {"query": req.query, "results": [], "answer": "", "total": 0}

    # 查询扩展后检索，不调用 LLM（LLM 由 /answer SSE 端点流式返回）
    chunks = _search_with_expansion(req.query, top_k=req.top_k * 2)
    top_chunks = chunks[: req.top_k]

    return {
        "query": req.query,
        "answer": "",
        "results": [
            {
                "chunk_id": c["chunk_id"],
                "doc_id": c["doc_id"],
                "doc_code": c["doc_code"],
                "document": {
                    "code": c["doc_code"],
                    "title": c["doc_title"],
                    "filename": c.get("filename", ""),
                },
                "clause_number": c["clause_number"],
                "clause_title": c["clause_title"],
                "content": c["content"],
                "score": c["score"],
                "page_number": c.get("page_number"),
                "chunk_index": c["chunk_index"],
                "total_chunks": c["total_chunks"],
                "figures": c.get("figures", []),
            }
            for c in top_chunks
        ],
        "total": len(top_chunks),
    }


@router.get("/answer")
def stream_answer(query: str, user: dict = Depends(get_current_user), top_k: int = 10):
    """SSE 流式返回 LLM 回答。"""
    chunks = _search_with_expansion(query, top_k=top_k * 2)
    top_chunks = chunks[:top_k]

    # Expand context with adjacent chunks and parent summary
    builder = ContextBuilder(max_prev_chunks=1, max_next_chunks=1, include_parent_summary=True)
    expanded = builder.expand(top_chunks)

    def generate():
        for token in _stream_llm_answer(query, expanded):
            if token:
                yield f"data: {json.dumps({'chunk': token})}\n\n"
        yield "event: done\ndata: \n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")
