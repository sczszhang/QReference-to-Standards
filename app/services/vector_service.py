import json
import logging
import os
import re
from typing import List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    logger.warning("sentence-transformers 未安装，向量嵌入功能不可用")
    SentenceTransformer = None

from app.database import get_connection
from app.models import SearchResult
from app.config import TOP_K, MIN_SCORE, ALPHA, VECTOR_TOP_K_MULTIPLIER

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


def embed_text(text: str) -> List[float]:
    model = get_model()
    vec = model.encode(text, normalize_embeddings=True)
    return vec.tolist()


def embed_texts(texts: List[str]) -> List[List[float]]:
    model = get_model()
    vecs = model.encode(texts, normalize_embeddings=True)
    return [v.tolist() for v in vecs]


def batch_insert_vectors(clause_ids: List[int], embeddings: List[List[float]]):
    conn = get_connection()
    conn.execute(
        text("INSERT INTO vss_clauses (clause_id, embedding) VALUES (:clause_id, :embedding)"),
        [{"clause_id": cid, "embedding": json.dumps(emb)} for cid, emb in zip(clause_ids, embeddings)]
    )
    conn.commit()
    conn.close()


def update_clause_vector(clause_id: int, new_content: str):
    """Replace a single clause's vector after admin edits content."""
    conn = get_connection()
    try:
        conn.execute(
            text("UPDATE clauses SET content = :content, is_corrected = 1 WHERE id = :id"),
            {"content": new_content, "id": clause_id}
        )
        new_vec = embed_texts([new_content])[0]
        conn.execute(
            text("DELETE FROM vss_clauses WHERE clause_id = :clause_id"),
            {"clause_id": clause_id}
        )
        conn.execute(
            text("INSERT INTO vss_clauses (clause_id, embedding) VALUES (:clause_id, :embedding)"),
            {"clause_id": clause_id, "embedding": json.dumps(new_vec)}
        )
        conn.commit()
    finally:
        conn.close()


def search_similar(query: str, top_k: int = TOP_K, doc_id: Optional[int] = None) -> List[SearchResult]:
    """混合搜索：向量语义相似度 + 关键词重叠评分，按综合得分排序。

    仅当文档条款同时满足语义相关和关键词匹配时才会返回，从而避免
    纯向量搜索中"同领域不同主题"的误召回（例如搜索"精度指标"返
    回图式标准中的"1:500"条款）。
    """
    # Extract keywords early so we can fail fast on empty / pure-stopword queries
    keywords = _extract_keywords(query)

    conn = get_connection()
    query_vec = embed_text(query)

    try:
        # ── Stage 1: vector candidates ──
        if doc_id:
            rows = conn.execute(
                text("SELECT id FROM clauses WHERE doc_id = :doc_id"),
                {"doc_id": doc_id}
            ).fetchall()
            ids = [r.id for r in rows]
            if not ids:
                return []
            placeholders = ", ".join(f":id_{i}" for i in range(len(ids)))
            params = {f"id_{i}": rid for i, rid in enumerate(ids)}
            vss_rows = conn.execute(
                text(f"SELECT clause_id, embedding FROM vss_clauses WHERE clause_id IN ({placeholders})"),
                params
            ).fetchall()
        else:
            vss_rows = conn.execute(
                text("SELECT clause_id, embedding FROM vss_clauses")
            ).fetchall()

        if not vss_rows:
            return []

        # Fetch extra candidates so keyword reranking has enough material
        scored = _rank_similar(query_vec, vss_rows, top_k * VECTOR_TOP_K_MULTIPLIER)
        if not scored:
            return []

        # ── Stage 2: fetch details for candidates ──
        clause_ids = [clause_id for clause_id, _ in scored]
        vec_sim_map = {clause_id: sim for clause_id, sim in scored}
        placeholders = ", ".join(f":id_{i}" for i in range(len(clause_ids)))
        params = {f"id_{i}": cid for i, cid in enumerate(clause_ids)}
        rows = conn.execute(
            text(f"""SELECT c.id, c.doc_id, c.clause_number, c.content, c.page_number,
                           d.title as doc_title, d.code as doc_code
                    FROM clauses c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.id IN ({placeholders})
                      AND (c.clause_type IS NULL OR c.clause_type NOT IN ('meta', 'appendix'))"""),
            params
        ).fetchall()

        # ── Stage 3: hybrid reranking ──
        hybrid: list[tuple[float, int, dict]] = []  # (combined, clause_id, rest)
        for row in rows:
            # Skip cover-page / page-header noise (no clause number + boilerplate content)
            if _is_noise_content(row.clause_number, row.content):
                continue
            vec_sim = vec_sim_map.get(row.id, 0.0)
            kw_score = _keyword_overlap(keywords, row.content)
            combined = ALPHA * vec_sim + (1.0 - ALPHA) * kw_score
            if combined < MIN_SCORE:
                continue
            hybrid.append((combined, row.id, {
                "doc_id": row.doc_id,
                "clause_number": row.clause_number,
                "content": row.content,
                "page_number": row.page_number,
                "document_title": row.doc_title,
                "document_code": row.doc_code,
            }))

        if not hybrid:
            return []

        # Sort by combined score descending, take top_k
        hybrid.sort(key=lambda x: x[0], reverse=True)
        top = hybrid[:top_k]

        return [
            SearchResult(
                clause_id=cid,
                doc_id=info["doc_id"],
                clause_number=info["clause_number"],
                content=info["content"],
                page_number=info["page_number"],
                document_title=info["document_title"],
                document_code=info["document_code"],
                score=round(score, 4),
            )
            for score, cid, info in top
        ]
    finally:
        conn.close()


def _rank_similar(query_vec: List[float], vss_rows, top_k: int):
    """Rank vss_rows by cosine similarity to query_vec.

    Uses NumPy when available for vectorized computation, falls back to pure Python.
    """
    try:
        import numpy as np
        ids = [row.clause_id for row in vss_rows]
        matrix = np.array([json.loads(row.embedding) for row in vss_rows])
        query_np = np.array(query_vec)
        norms = np.linalg.norm(matrix, axis=1)
        query_norm = np.linalg.norm(query_np)
        if query_norm == 0:
            return []
        sims = matrix @ query_np / (norms * query_norm)
        # Handle zero-norm rows (set their similarity to 0)
        sims = np.where(norms == 0, 0.0, sims)
        top_indices = np.argsort(sims)[-top_k:][::-1]
        return [(int(ids[i]), float(sims[i])) for i in top_indices]
    except ImportError:
        pass

    # Pure Python fallback
    scored = []
    for row in vss_rows:
        vec = json.loads(row.embedding)
        sim = _cosine_similarity(query_vec, vec)
        scored.append((row.clause_id, sim))
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:top_k]


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5
    return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0


# ── Keyword-enhanced hybrid search ──

# Common stop characters not useful for matching Chinese technical text.
_STOP_CHARS = frozenset('的了在是与我有着不和就对以要到会也能上下中')


def _extract_keywords(query: str) -> List[str]:
    """Extract search tokens from a mixed Chinese/English query.

    Returns alphanumeric tokens (e.g. ``"1:500"``, ``"GB"``) and CJK bigrams
    (e.g. ``"精度"``, ``"指标"``) so that keyword overlap can discriminate
    between documents in the same domain but on different topics.
    """
    tokens: list[str] = []

    # Alphanumeric tokens (codes, numbers, ratios)
    for m in re.finditer(r'[A-Za-z0-9:./]+', query):
        t = m.group().strip().lower()
        if len(t) >= 1:
            tokens.append(t)

    # CJK bigrams — these capture Chinese compound words like 精度/指标
    cjk = re.findall(r'[一-鿿]', query)
    for i in range(len(cjk) - 1):
        bigram = cjk[i] + cjk[i + 1]
        tokens.append(bigram)

    # Individual CJK chars (excluding stop chars)
    for ch in cjk:
        if ch not in _STOP_CHARS:
            tokens.append(ch)

    return list(set(tokens))


_NOISE_RE = re.compile(
    r'^(?:UDC|ICS|GB[ /T]*[\d.]+-[\d]+|ISBN|定价|\d+\.\d+ 元|目\s*次|前\s*言|'
    r'中华人民共和国国家标准|中华人民共和国行业标准|'
    r'General code for|Specification for|Code for|'
    r'GB/T \d+[\s\S]{0,30})$'
)

# Clauses without a clause number that contain only section/header boilerplate
_META_RE = re.compile(
    r'^(?:前\s*言|引\s*言|目\s*次|範\s*圍|范\s*围|'
    r'规范性引用文件|术语和定义|参考文獻|参考文\s*献|'
    r'\d+\s*(?:\.\s*)?(?:范围|规范性引用文件|术语和定义|通则|总则))'
)


def _is_noise_content(clause_number: str | None, content: str) -> bool:
    """Check if a clause is cover-page / page-header noise rather than real content."""
    if clause_number and clause_number.strip():
        return False  # has a clause number → real content
    if not content or len(content.strip()) < 30:
        return True   # too short with no clause number → noise
    stripped = content.strip()
    if _NOISE_RE.search(stripped):
        return True   # matches standard-number boilerplate patterns
    # Check first 3 lines for meta section markers
    top_lines = stripped.split('\n')[:3]
    for line in top_lines:
        if _META_RE.match(line.strip()):
            return True   # TOC / foreword / scope / references
    # If content starts with standard code and immediately contains meta section
    if len(top_lines) >= 2:
        first_two = ' '.join(l.strip() for l in top_lines[:2])
        if _NOISE_RE.search(first_two):
            return True
    # TOC with multiple numbered entries (e.g. "1 范围...\n2 规范性引用文件...")
    toc_lines = [l for l in stripped.split('\n') if l.strip()]
    if len(toc_lines) >= 4:
        numbered = sum(1 for l in toc_lines if re.match(r'^[\d.]+(?:\s+[A-Za-z一-鿿])|^[A-Z]\.\d+', l.strip()))
        if numbered >= len(toc_lines) * 0.5:
            return True   # looks like a table of contents
    return False


def _keyword_overlap(tokens: List[str], content: str) -> float:
    """Fraction of query tokens that appear in *content* (case-insensitive).

    Returns 0.0 when *tokens* is empty (no signal → don't penalise).
    """
    if not tokens:
        return 0.0
    lower = content.lower()
    hits = sum(1 for t in tokens if t in lower)
    return hits / len(tokens)
