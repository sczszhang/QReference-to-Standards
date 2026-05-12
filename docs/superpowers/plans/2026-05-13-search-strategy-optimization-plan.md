# 搜索策略优化实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 引入 Typesense 替代自建混合搜索，增加查询意图识别、字段权重、高亮上下文摘要

**Architecture:**
- 新增意图识别规则分类器，将查询分为规范编号/条款编号/限定搜索/概念搜索四类
- Typesense 作为专职搜索引擎，内置向量+全文混合搜索、字段权重、高亮
- Typesense 不可用时自动降级到现有 MySQL 向量搜索

**Tech Stack:** Python, Typesense, sentence-transformers, FastAPI, MySQL

---

### Task 1: 添加 Typesense 依赖与配置

**Files:**
- Modify: `requirements.txt`
- Modify: `app/config.py`

- [ ] **Step 1: 添加 typesense 包到 requirements.txt**

```txt
# ── Search engine ──
typesense>=0.17.0
```

- [ ] **Step 2: 添加 Typesense 配置项到 config.py**

在 `# Vector search config` 段落之后、`# OCR config` 之前，插入：

```python
# Typesense config
TYPESENSE_HOST = os.getenv("TYPESENSE_HOST", "localhost")
TYPESENSE_PORT = int(os.getenv("TYPESENSE_PORT", "8108"))
TYPESENSE_PROTOCOL = os.getenv("TYPESENSE_PROTOCOL", "http")
TYPESENSE_API_KEY = os.getenv("TYPESENSE_API_KEY", "xyz")
TYPESENSE_COLLECTION = os.getenv("TYPESENSE_COLLECTION", "clauses")
```

- [ ] **Step 3: Install**

Run: `pip install typesense`

---

### Task 2: Schema — 新增 HighlightInfo

**Files:**
- Modify: `app/schemas/schemas.py`

- [ ] **Step 1: 在 FigureResponse 之后新增 HighlightInfo**

```python
class HighlightInfo(BaseModel):
    snippet: Optional[str] = None
    standard_number: Optional[str] = None
    clause_number: Optional[str] = None
```

- [ ] **Step 2: 在 SearchResultItem 中追加 highlight 字段**

```python
class SearchResultItem(BaseModel):
    clause_id: int
    doc_id: Optional[int] = None
    clause_number: Optional[str] = None
    content: str
    page_number: Optional[int] = None
    document: DocumentInfo
    score: float
    figures: List[FigureResponse] = []
    highlight: Optional[HighlightInfo] = None  # 新增
```

---

### Task 3: 意图识别服务（TDD）

**Files:**
- Create: `app/services/intent_service.py`
- Create: `tests/test_intent_service.py`

- [ ] **Step 1: 写测试文件 skeleton**

```python
"""Tests for intent_service.py — query intent classification."""
import pytest
from app.services.intent_service import classify, IntentType, Intent


def test_classify_code_query_gb():
    """Pure standard code → CODE_QUERY."""
    intent = classify("GB/T 7929-2017")
    assert intent.type == IntentType.CODE_QUERY
    assert intent.standard_code == "GB/T 7929-2017"


def test_classify_code_query_ch():
    """行业标准编号 → CODE_QUERY."""
    intent = classify("CH/T 2008-2005")
    assert intent.type == IntentType.CODE_QUERY
    assert intent.standard_code == "CH/T 2008-2005"


def test_classify_code_query_no_slash():
    """省略斜杠的规范编号 → CODE_QUERY."""
    intent = classify("GB 50026-2020")
    assert intent.type == IntentType.CODE_QUERY
    assert intent.standard_code == "GB 50026-2020"


def test_classify_clause_query_dotted():
    """纯数字条款编号 → CLAUSE_QUERY."""
    intent = classify("4.2.3")
    assert intent.type == IntentType.CLAUSE_QUERY
    assert intent.clause_number == "4.2.3"


def test_classify_clause_query_chinese():
    """中文条款编号 → CLAUSE_QUERY."""
    intent = classify("第一条")
    assert intent.type == IntentType.CLAUSE_QUERY
    assert intent.clause_number == "第一条"


def test_classify_clause_query_compound():
    """复合中文条款编号 → CLAUSE_QUERY."""
    intent = classify("第十二条")
    assert intent.type == IntentType.CLAUSE_QUERY
    assert intent.clause_number == "第十二条"


def test_classify_filtered_search():
    """规范编号 + 概念文本 → FILTERED_SEARCH."""
    intent = classify("GB/T 7929 高程精度")
    assert intent.type == IntentType.FILTERED_SEARCH
    assert intent.standard_code == "GB/T 7929"


def test_classify_filtered_search_dashed_code():
    """带年份的规范编号 + 概念文本 → FILTERED_SEARCH."""
    intent = classify("GB/T 7929-2017 高程精度要求")
    assert intent.type == IntentType.FILTERED_SEARCH
    assert intent.standard_code == "GB/T 7929-2017"


def test_classify_concept_search():
    """无规范/条款匹配 → CONCEPT_SEARCH."""
    intent = classify("高程精度要求")
    assert intent.type == IntentType.CONCEPT_SEARCH
    assert intent.standard_code is None
    assert intent.clause_number is None


def test_classify_concept_search_mixed_text():
    """含数字但不匹配任何编号模式 → CONCEPT_SEARCH."""
    intent = classify("1:500地形图精度要求")
    assert intent.type == IntentType.CONCEPT_SEARCH


def test_classify_empty_query():
    """空字符串 → CONCEPT_SEARCH."""
    intent = classify("")
    assert intent.type == IntentType.CONCEPT_SEARCH
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `pytest tests/test_intent_service.py -v`
Expected: ModuleNotFoundError / ImportError (intent_service.py 还不存在)

- [ ] **Step 3: 实现 intent_service.py**

```python
"""Query intent classification for surveying standards knowledge base.

Classifies search queries into four types:
- CODE_QUERY: pure standard code lookup
- CLAUSE_QUERY: pure clause number lookup
- FILTERED_SEARCH: standard code + concept text
- CONCEPT_SEARCH: free-form concept/requirement search
"""

import re
from enum import Enum
from dataclasses import dataclass
from typing import Optional


class IntentType(Enum):
    CODE_QUERY = "code_query"
    CLAUSE_QUERY = "clause_query"
    FILTERED_SEARCH = "filtered_search"
    CONCEPT_SEARCH = "concept_search"


@dataclass
class Intent:
    type: IntentType
    standard_code: Optional[str] = None
    clause_number: Optional[str] = None
    raw_query: str = ""


# ── Patterns ──

# Standard codes: GB/T 7929-2017, GB 50026-2020, CH/T 2008-2005, CJJ 8-2011, etc.
_FULL_CODE_RE = re.compile(
    r'^(GB|CH|CJJ|JGJ|DL|SL|TB)(?:[ /])?(\d+(?:\.\d+)?)(?:[-–—](\d{4}))?$',
    re.IGNORECASE
)

# Embedded standard code (anywhere in query)
_EMBEDDED_CODE_RE = re.compile(
    r'(GB|CH|CJJ|JGJ|DL|SL|TB)(?:[ /])?(\d+(?:\.\d+)?)(?:[-–—](\d{4}))?',
    re.IGNORECASE
)

# Dotted clause numbers: 4.2.3, 5.1, A.1
_DOTTED_CLAUSE_RE = re.compile(r'^(\d+\.\d+(?:\.\d+)?)$')

# Chinese clause numbers: 第一条, 第十二条, 第一百零八条
_CHINESE_CLAUSE_RE = re.compile(r'^第[一二三四五六七八九十百千\d]+条$')


def classify(query: str) -> Intent:
    """Classify a search query into an Intent type."""
    raw = query.strip()
    intent = Intent(type=IntentType.CONCEPT_SEARCH, raw_query=raw)

    if not raw:
        return intent

    # Try full-code match (entire query is a standard code)
    m = _FULL_CODE_RE.match(raw)
    if m:
        intent.type = IntentType.CODE_QUERY
        intent.standard_code = m.group(0)
        return intent

    # Try clause number match
    if _DOTTED_CLAUSE_RE.match(raw):
        intent.type = IntentType.CLAUSE_QUERY
        intent.clause_number = raw
        return intent

    if _CHINESE_CLAUSE_RE.match(raw):
        intent.type = IntentType.CLAUSE_QUERY
        intent.clause_number = raw
        return intent

    # Try embedded standard code (FILTERED_SEARCH)
    m = _EMBEDDED_CODE_RE.search(raw)
    if m:
        intent.type = IntentType.FILTERED_SEARCH
        intent.standard_code = m.group(0)
        return intent

    return intent


def extract_search_text(query: str, standard_code: Optional[str] = None) -> str:
    """Strip the standard code portion from a FILTERED_SEARCH query."""
    if not standard_code:
        return query
    # Remove the standard code from the query, returning the remaining concept text
    remaining = _EMBEDDED_CODE_RE.sub('', query).strip()
    return remaining
```

- [ ] **Step 4: 再次运行测试，确认全部通过**

Run: `pytest tests/test_intent_service.py -v`
Expected: 11 passed

- [ ] **Step 5: Commit**

```bash
git add app/services/intent_service.py tests/test_intent_service.py
git commit -m "feat: add query intent classification service"
```

---

### Task 4: Typesense 搜索服务

**Files:**
- Create: `app/services/typesense_service.py`
- Create: `tests/test_typesense_service.py`
- Modify: `app/config.py` (if any config changes missing)

- [ ] **Step 1: 写测试文件**

```python
"""Tests for typesense_service.py — Typesense search client."""
import pytest
from unittest.mock import patch, MagicMock
from app.services.typesense_service import (
    get_client, search, upsert_clause, delete_clause, RichSearchResult,
)


class TestSearch:
    def test_search_returns_results(self):
        """Mock Typesense and verify search returns formatted results."""
        mock_response = {
            "hits": [
                {
                    "document": {
                        "id": "1", "clause_number": "4.2.3",
                        "content": "高程精度要求为±0.5m",
                        "standard_code": "GB/T 7929-2017",
                        "standard_title": "地形图图式",
                        "doc_id": 1, "page_number": 12,
                    },
                    "text_match_info": {"score": 123456},
                    "highlights": [
                        {"field": "content", "snippet": "高程精度要求为<b>±0.5m</b>",
                         "indices": [4, 5, 6]},
                    ],
                }
            ],
            "found": 1,
        }

        with patch("app.services.typesense_service.get_client") as mock_get:
            mock_client = MagicMock()
            mock_client.collections.__getitem__.return_value.documents.search.return_value = mock_response
            mock_get.return_value = mock_client

            results = search("高程精度", top_k=5)

        assert len(results) == 1
        assert results[0].clause_id == 1
        assert results[0].clause_number == "4.2.3"
        assert results[0].highlight_snippet == "高程精度要求为<b>±0.5m</b>"
        assert results[0].score > 0

    def test_search_empty_results(self):
        """No matches → empty list."""
        with patch("app.services.typesense_service.get_client") as mock_get:
            mock_client = MagicMock()
            mock_client.collections.__getitem__.return_value.documents.search.return_value = {
                "hits": [], "found": 0
            }
            mock_get.return_value = mock_client

            results = search("zzzznothingzzzz", top_k=5)
        assert results == []

    def test_search_with_doc_id(self):
        """doc_id filter passed to Typesense as filter_by."""
        with patch("app.services.typesense_service.get_client") as mock_get:
            mock_client = MagicMock()
            mock_client.collections.__getitem__.return_value.documents.search.return_value = {
                "hits": [], "found": 0
            }
            mock_get.return_value = mock_client

            search("高程精度", top_k=5, doc_id=1)
            # Verify filter_by was set
            call_kwargs = mock_client.collections.__getitem__.return_value.documents.search.call_args[1]
            assert "filter_by" in call_kwargs
            assert "doc_id:=1" in call_kwargs["filter_by"]

    def test_search_fallback_on_connection_error(self):
        """Typesense unreachable → return None (trigger fallback)."""
        with patch("app.services.typesense_service.get_client") as mock_get:
            mock_client = MagicMock()
            mock_client.collections.__getitem__.return_value.documents.search.side_effect = ConnectionError("Typesense down")
            mock_get.return_value = mock_client

            result = search("高程精度", top_k=5)
            assert result is None


class TestUpsertDelete:
    def test_upsert_clause(self):
        with patch("app.services.typesense_service.get_client") as mock_get:
            mock_client = MagicMock()
            mock_get.return_value = mock_client
            result = upsert_clause({
                "id": 1, "clause_number": "4.2.3", "content": "test",
                "standard_code": "GB/T 1", "standard_title": "Test",
                "doc_id": 1, "page_number": 1, "content_embedding": [0.1] * 768,
            })
            assert result is True

    def test_delete_clause(self):
        with patch("app.services.typesense_service.get_client") as mock_get:
            mock_client = MagicMock()
            mock_get.return_value = mock_client
            result = delete_clause(1)
            assert result is True
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `pytest tests/test_typesense_service.py -v`
Expected: ModuleNotFoundError (typesense_service.py 还不存在)

- [ ] **Step 3: 实现 typesense_service.py（含 RichSearchResult + search_with_highlights）**

```python
"""Typesense search service for surveying standards knowledge base.

Provides hybrid (vector + full-text) search with field weights,
highlighting, and automatic fallback to MySQL vector search.
"""

import json
import logging
from dataclasses import dataclass
from typing import Optional, List, Dict, Any, Tuple

import typesense
from typesense.exceptions import TypesenseClientError

from app import config

logger = logging.getLogger(__name__)

_client = None


@dataclass
class RichSearchResult:
    """Search result with highlight info from Typesense."""
    clause_id: int
    clause_number: Optional[str] = None
    content: str = ""
    page_number: Optional[int] = None
    document_title: str = ""
    document_code: Optional[str] = ""
    score: float = 0.0
    doc_id: Optional[int] = None
    highlight_snippet: str = ""
    highlight_standard: str = ""
    highlight_clause: str = ""


def _init_collection(client: typesense.Client):
    """Create the clauses collection if it doesn't exist."""
    try:
        client.collections["clauses"].retrieve()
    except TypesenseClientError:
        schema = {
            "name": config.TYPESENSE_COLLECTION,
            "fields": [
                {"name": "id", "type": "int32"},
                {"name": "clause_number", "type": "string", "optional": True},
                {"name": "clause_title", "type": "string", "optional": True},
                {"name": "content", "type": "string"},
                {"name": "standard_code", "type": "string"},
                {"name": "standard_title", "type": "string"},
                {"name": "doc_id", "type": "int32"},
                {"name": "page_number", "type": "int32", "optional": True},
                {
                    "name": "content_embedding",
                    "type": "float[]",
                    "num_dim": config.EMBEDDING_DIM,
                },
            ],
            "default_sorting_field": "id",
        }
        client.collections.create(schema)
        logger.info("Created Typesense collection: %s", config.TYPESENSE_COLLECTION)


def get_client() -> typesense.Client:
    """Get or create the Typesense client singleton."""
    global _client
    if _client is None:
        _client = typesense.Client({
            "nodes": [{
                "host": config.TYPESENSE_HOST,
                "port": config.TYPESENSE_PORT,
                "protocol": config.TYPESENSE_PROTOCOL,
            }],
            "api_key": config.TYPESENSE_API_KEY,
            "connection_timeout_seconds": 3,
        })
        try:
            _init_collection(_client)
        except Exception as e:
            logger.warning("Typesense init failed: %s. Will use fallback.", e)
            _client = None
    return _client


def search(query: str, top_k: int = 10, doc_id: Optional[int] = None) -> Optional[List[RichSearchResult]]:
    """Hybrid search via Typesense.

    Returns None when Typesense is unreachable (caller should fall back).
    Returns List[RichSearchResult] on success (may be empty).
    """
    client = get_client()
    if client is None:
        return None

    from app.services.vector_service import embed_text
    query_vec = embed_text(query)

    search_params: Dict[str, Any] = {
        "q": query,
        "query_by": "content,standard_code,standard_title,clause_number,clause_title",
        "query_by_weights": "1,5,5,3,4",
        "hybrid": True,
        "vector_query": f"content_embedding:({json.dumps(query_vec)})",
        "min_score": config.MIN_SCORE,  # 强制最小匹配，Typesense 内建 tokenizer 不做部分匹配
        "highlight_fields": "content,standard_code,standard_title,clause_number",
        "highlight_full_fields": "content",
        "snippet_size": 100,
        "highlight_affix_num_tokens": 30,
        "per_page": top_k,
    }

    if doc_id is not None:
        search_params["filter_by"] = f"doc_id:={doc_id}"

    try:
        response = client.collections[config.TYPESENSE_COLLECTION].documents.search(search_params)
    except Exception as e:
        logger.warning("Typesense search failed: %s", e)
        return None

    hits = response.get("hits", [])
    if not hits:
        return []

    results = []
    for hit in hits:
        doc = hit["document"]
        highlight = _extract_highlight(hit)
        results.append(RichSearchResult(
            clause_id=int(doc["id"]),
            doc_id=doc.get("doc_id"),
            clause_number=doc.get("clause_number"),
            content=doc.get("content", ""),
            page_number=doc.get("page_number"),
            document_title=doc.get("standard_title", ""),
            document_code=doc.get("standard_code", ""),
            score=round(hit.get("text_match_info", {}).get("score", 0) / 1e6, 4),
            highlight_snippet=highlight.get("snippet", ""),
            highlight_standard=highlight.get("standard_number", ""),
            highlight_clause=highlight.get("clause_number", ""),
        ))
    return results


def _extract_highlight(hit: dict) -> dict:
    """Extract highlight snippet from Typesense response."""
    highlights = hit.get("highlights", [])
    snippet = ""
    std_num = ""
    clause_num = ""
    for h in highlights:
        field = h.get("field", "")
        if field == "content":
            snippet = h.get("snippet", "")
        elif field == "standard_code":
            std_num = h.get("snippet", "")
        elif field == "clause_number":
            clause_num = h.get("snippet", "")
    return {
        "snippet": snippet,
        "standard_number": std_num,
        "clause_number": clause_num,
    }


def upsert_clause(clause_data: dict) -> bool:
    """Upsert a single clause document into Typesense."""
    client = get_client()
    if client is None:
        return False
    try:
        client.collections[config.TYPESENSE_COLLECTION].documents.upsert(clause_data)
        return True
    except Exception as e:
        logger.error("Typesense upsert failed: %s", e)
        return False


def delete_clause(clause_id: int) -> bool:
    """Delete a clause document from Typesense."""
    client = get_client()
    if client is None:
        return False
    try:
        client.collections[config.TYPESENSE_COLLECTION].documents[str(clause_id)].delete()
        return True
    except Exception as e:
        logger.error("Typesense delete failed: %s", e)
        return False
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `pytest tests/test_typesense_service.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add app/services/typesense_service.py tests/test_typesense_service.py
git commit -m "feat: add Typesense search service with hybrid search and highlighting"
```

---

### Task 5: 数据同步脚本

**Files:**
- Create: `scripts/sync_typesense.py`

- [ ] **Step 1: 实现同步脚本**

```python
#!/usr/bin/env python3
"""Sync clauses from MySQL to Typesense.

Usage:
    python scripts/sync_typesense.py --rebuild    # Full rebuild (drops & recreates collection)
    python scripts/sync_typesense.py              # Incremental: upsert all clauses
    python scripts/sync_typesense.py --dry-run    # Preview without writing
"""

import argparse
import json
import logging
import sys
from typing import List, Dict, Any

from sqlalchemy import text

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def fetch_all_clauses() -> List[Dict[str, Any]]:
    """Read all clauses with document info from MySQL."""
    from app.database import get_connection

    conn = get_connection()
    try:
        rows = conn.execute(text("""
            SELECT c.id, c.doc_id, c.clause_number, c.title AS clause_title,
                   c.content, c.page_number,
                   d.title AS standard_title, d.code AS standard_code
            FROM clauses c
            JOIN documents d ON c.doc_id = d.id
            ORDER BY c.id
        """)).fetchall()
        return [
            {
                "id": row.id,
                "doc_id": row.doc_id,
                "clause_number": row.clause_number or "",
                "clause_title": row.clause_title or "",
                "content": row.content,
                "page_number": row.page_number or 0,
                "standard_code": row.standard_code or "",
                "standard_title": row.standard_title or "",
            }
            for row in rows
        ]
    finally:
        conn.close()


def generate_embeddings(clauses: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Generate content_embedding for each clause."""
    from app.services.vector_service import embed_texts

    contents = [c["content"] for c in clauses]
    logger.info("Generating %d embeddings...", len(contents))
    vectors = embed_texts(contents)

    for clause, vec in zip(clauses, vectors):
        clause["content_embedding"] = vec
    return clauses


def rebuild_collection(client):
    """Drop and recreate the Typesense collection."""
    from app import config

    try:
        client.collections[config.TYPESENSE_COLLECTION].delete()
        logger.info("Deleted existing collection")
    except Exception:
        pass  # may not exist yet

    # Re-initialize — next get_client() call recreates the collection
    from app.services.typesense_service import get_client
    get_client()


def sync(client, clauses: List[Dict[str, Any]], dry_run: bool = False):
    """Batch import clauses into Typesense."""
    from app import config

    if dry_run:
        logger.info("DRY RUN: would import %d clauses", len(clauses))
        return

    documents = []
    for c in clauses:
        documents.append({
            "id": c["id"],
            "clause_number": c["clause_number"],
            "clause_title": c["clause_title"],
            "content": c["content"],
            "standard_code": c["standard_code"],
            "standard_title": c["standard_title"],
            "doc_id": c["doc_id"],
            "page_number": c["page_number"],
            "content_embedding": c["content_embedding"],
        })

    logger.info("Importing %d clauses to Typesense...", len(documents))
    result = client.collections[config.TYPESENSE_COLLECTION].documents.import_(documents)
    errors = sum(1 for r in result if not r.get("success"))
    if errors:
        logger.warning("%d documents failed to import", errors)
    logger.info("Import complete: %d succeeded, %d failed", len(documents) - errors, errors)


def main():
    parser = argparse.ArgumentParser(description="Sync clauses to Typesense")
    parser.add_argument("--rebuild", action="store_true", help="Drop and recreate collection")
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing")
    args = parser.parse_args()

    # Need to bootstrap app config before importing
    from app import config as app_config  # noqa: F401
    from app.services.typesense_service import get_client

    client = get_client()
    if client is None and not args.dry_run:
        logger.error("Typesense is not available")
        sys.exit(1)

    if args.rebuild:
        rebuild_collection(client)

    clauses = fetch_all_clauses()
    if not clauses:
        logger.info("No clauses found in database")
        return

    clauses = generate_embeddings(clauses)
    sync(client, clauses, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
```

Run: `python scripts/sync_typesense.py --dry-run`
Expected: Lists number of clauses found and confirms dry-run mode

- [ ] **Step 2: Commit**

```bash
git add scripts/sync_typesense.py
git commit -m "feat: add Typesense sync script"
```

---

### Task 6: 接入搜索路由

**Files:**
- Modify: `app/routers/search.py`
- Modify: `app/schemas/schemas.py` (already done in Task 2)
- Modify: `requirements.txt` (already done in Task 1)

- [ ] **Step 1: 重写 search.py 接入新流程**

```python
from fastapi import APIRouter, Depends
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user
from app.schemas.schemas import SearchRequest, SearchResponse, SearchResultItem, DocumentInfo, FigureResponse, HighlightInfo
from app.models import SearchResult
from app.services.intent_service import classify, IntentType, extract_search_text
from app.services.typesense_service import search as typesense_search
from app.services.vector_service import search_similar

router = APIRouter(prefix="/api/search", tags=["search"])


def _fetch_figures(conn, results: list) -> dict:
    """Batch fetch figures for all unique (doc_id, page_number) pairs."""
    pairs = {(r.doc_id, r.page_number) for r in results if r.page_number}
    fig_map = {}
    if pairs:
        conditions = []
        params = {}
        for i, (did, pg) in enumerate(pairs):
            conditions.append(f"(doc_id = :doc_{i} AND page_number = :page_{i})")
            params[f"doc_{i}"] = did
            params[f"page_{i}"] = pg
        fig_rows = conn.execute(
            text(f"SELECT id, doc_id, page_number, caption, figure_type FROM figures WHERE {' OR '.join(conditions)}"),
            params
        ).fetchall()
        for f in fig_rows:
            key = (f.doc_id, f.page_number)
            fig_map.setdefault(key, []).append(
                FigureResponse(id=f.id, doc_id=f.doc_id, page_number=f.page_number,
                               caption=f.caption, figure_type=f.figure_type)
            )
    return fig_map


def _build_search_result(row) -> SearchResult:
    """Build a SearchResult from a MySQL row."""
    return SearchResult(
        clause_id=row.id,
        doc_id=row.doc_id,
        clause_number=row.clause_number,
        content=row.content,
        page_number=row.page_number,
        document_title=row.doc_title,
        document_code=row.doc_code,
        score=1.0,
    )


def _to_response_items(results: list, req, fig_map: dict, highlights: dict = None) -> list:
    """Convert search results to response items."""
    items = []
    for r in results:
        key = (r.doc_id, r.page_number)
        highlight_info = None
        if highlights:
            h = highlights.get(r.clause_id, {})
            if h.get("snippet"):
                highlight_info = HighlightInfo(
                    snippet=h["snippet"],
                    standard_number=h.get("standard_number"),
                    clause_number=h.get("clause_number"),
                )
        items.append(SearchResultItem(
            clause_id=r.clause_id,
            doc_id=r.doc_id,
            clause_number=r.clause_number,
            content=r.content,
            page_number=r.page_number,
            document=DocumentInfo(title=r.document_title, code=r.document_code),
            score=r.score,
            figures=fig_map.get(key, []),
            highlight=highlight_info,
        ))
    return items


def _code_query(code: str) -> SearchResponse:
    """Handle CODE_QUERY: look up document by standard code."""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id, title, code FROM documents WHERE code = :code LIMIT 1"),
            {"code": code}
        ).fetchone()
        if not row:
            return SearchResponse(query=code, results=[], total=0)
        return SearchResponse(query=code, results=[
            SearchResultItem(
                clause_id=0, doc_id=row.id,
                content=f"规范 {row.code} {row.title}",
                document=DocumentInfo(title=row.title, code=row.code),
                score=1.0,
            )
        ], total=1)
    finally:
        conn.close()


def _clause_query(clause_number: str) -> SearchResponse:
    """Handle CLAUSE_QUERY: look up clause by number."""
    conn = get_connection()
    try:
        rows = conn.execute(
            text("""SELECT c.id, c.doc_id, c.clause_number, c.content, c.page_number,
                           d.title AS doc_title, d.code AS doc_code
                    FROM clauses c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.clause_number = :num
                    LIMIT 20"""),
            {"num": clause_number}
        ).fetchall()
        if not rows:
            return SearchResponse(query=clause_number, results=[], total=0)
        results = [_build_search_result(r) for r in rows]
        fig_map = _fetch_figures(conn, results)
        items = _to_response_items(results, clause_number, fig_map)
        return SearchResponse(query=clause_number, results=items, total=len(items))
    finally:
        conn.close()


@router.post("", response_model=SearchResponse)
def search(req: SearchRequest, user: dict = Depends(get_current_user)):
    intent = classify(req.query)

    # ── Direct lookups ──
    if intent.type == IntentType.CODE_QUERY:
        return _code_query(intent.standard_code)

    if intent.type == IntentType.CLAUSE_QUERY:
        return _clause_query(intent.clause_number)

    # ── Typesense search ──
    resolved_doc_id = req.doc_id
    search_query = req.query

    if intent.type == IntentType.FILTERED_SEARCH:
        # Look up doc_id from standard code, strip code from query
        conn = get_connection()
        try:
            row = conn.execute(
                text("SELECT id FROM documents WHERE code LIKE :code LIMIT 1"),
                {"code": f"%{intent.standard_code}%"}
            ).fetchone()
            if row:
                resolved_doc_id = row.id
        finally:
            conn.close()
        search_query = extract_search_text(req.query, intent.standard_code)

    # Try Typesense, fall back to MySQL vector search
    ts_results = typesense_search(search_query, top_k=req.top_k, doc_id=resolved_doc_id)

    if ts_results is not None:
        # RichSearchResult includes highlight data — extract it
        results = ts_results
        highlights = {}
        for r in results:
            if r.highlight_snippet:
                highlights[r.clause_id] = {
                    "snippet": r.highlight_snippet,
                    "standard_number": r.highlight_standard,
                    "clause_number": r.highlight_clause,
                }
    else:
        results = search_similar(search_query, top_k=req.top_k, doc_id=resolved_doc_id)
        highlights = {}

    conn = get_connection()
    try:
        fig_map = _fetch_figures(conn, results)
    finally:
        conn.close()

    items = _to_response_items(results, req, fig_map, highlights)
    return SearchResponse(query=req.query, results=items, total=len(items))
```

- [ ] **Step 2: 运行现有测试，确认不改破坏已有的 mock 测试**

Run: `pytest tests/test_integration.py::TestSearch -v`
Expected: 5 passed (the search tests mock `search_similar` at the module level)

**注意**：当前的集成测试 mock 的是 `app.routers.search.search_similar`。新代码需要修改测试中的 mock patch path（见 Task 7），但现有功能应通过。

- [ ] **Step 3: Commit**

```bash
git add app/routers/search.py
git commit -m "feat: wire up Typesense search with intent recognition and fallback"
```

---

### Task 7: 更新集成测试

**Files:**
- Modify: `tests/test_integration.py`

- [ ] **Step 1: 更新 TestSearch 中的 mock patch**

现有测试 mock `app.routers.search.search_similar`。由于新的 search 路由在 Typesense 失败时 fallback 到 `search_similar`，测试中需要 mock 正确的路径。

关键改动：mock `app.services.typesense_service.search`（让 Typesense 返回 None → 触发 fallback），同时保持现有的 `search_similar` mock。

```python
class TestSearch:
    # ... (existing fixtures unchanged)

    def test_search_returns_results(self, client, user_token):
        """Search query matching seeded clauses → results (fallback to vector search)."""
        from app.models import SearchResult
        mock_results = [
            SearchResult(
                clause_id=1, clause_number="4.2.3",
                content="1:500地形图高程精度要求为±0.5m",
                page_number=12, document_title="地形图图式",
                document_code="GB/T 7929-2017", score=0.89
            ),
            SearchResult(
                clause_id=2, clause_number="4.2.4",
                content="1:1000地形图高程精度要求为±1.0m",
                page_number=12, document_title="地形图图式",
                document_code="GB/T 7929-2017", score=0.75
            ),
        ]

        with patch("app.services.typesense_service.search",
                   return_value=None):  # Typesense unavailable → fallback
            with patch("app.routers.search.search_similar",
                       return_value=mock_results):
                resp = client.post(
                    "/api/search",
                    headers={"Authorization": f"Bearer {user_token}"},
                    json={"query": "高程精度", "top_k": 5}
                )
        assert resp.status_code == 200
        data = resp.json()
        assert data["query"] == "高程精度"
        assert data["total"] == 2
        assert len(data["results"]) == 2
        # highlight should be None (fallback path has no highlight data)
        assert data["results"][0].get("highlight") is None

    def test_search_returns_highlight_with_typesense(self, client, user_token):
        """When Typesense is available, results include highlight info."""
        from app.models import SearchResult
        mock_ts_results = [
            SearchResult(
                clause_id=1, clause_number="4.2.3",
                content="1:500地形图高程精度要求为±0.5m",
                page_number=12, document_title="地形图图式",
                document_code="GB/T 7929-2017", score=0.89,
                doc_id=1,
            ),
        ]
        mock_ts_response = {
            "hits": [
                {
                    "document": {
                        "id": "1", "clause_number": "4.2.3",
                        "content": "1:500地形图高程精度要求为±0.5m",
                        "standard_code": "GB/T 7929-2017",
                        "standard_title": "地形图图式",
                        "doc_id": 1, "page_number": 12,
                    },
                    "text_match_info": {"score": 890000},
                    "highlights": [
                        {"field": "content", "snippet": "高程精度要求为<b>±0.5m</b>",
                         "indices": [0]},
                    ],
                }
            ],
            "found": 1,
        }

        with patch("app.services.typesense_service.get_client") as mock_get:
            mock_client = MagicMock()
            mock_client.collections.__getitem__.return_value.documents.search.return_value = mock_ts_response
            mock_get.return_value = mock_client

            resp = client.post(
                "/api/search",
                headers={"Authorization": f"Bearer {user_token}"},
                json={"query": "高程精度", "top_k": 5}
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        hl = data["results"][0].get("highlight")
        assert hl is not None
        assert "±0.5m" in hl["snippet"]
```

- [ ] **Step 2: 运行所有测试，确认通过**

Run: `pytest tests/ -v`
Expected: all tests pass

- [ ] **Step 3: Commit**

```bash
git add tests/test_integration.py
git commit -m "test: update search integration tests for Typesense path"
```

---

### Task 8: 接入 OCR 完成和编辑修正的增量同步

**Files:**
- Modify: `app/routers/documents.py`（OCR 完成后同步）
- Modify: `app/routers/feedback.py`（编辑修正后同步）

- [ ] **Step 1: 在 documents.py 中 vector 同步后追加 Typesense 同步**

在 `documents.py` 中 `batch_insert_vectors(all_clause_ids, vectors)` 之后，添加：

```python
# Typesense sync
try:
    from app.services.typesense_service import upsert_clause
    from app.services.vector_service import embed_texts as gen_embeddings
    # Re-fetch the clauses we just inserted to get full data
    conn2 = get_connection()
    try:
        clause_rows = conn2.execute(
            text("""SELECT c.id, c.doc_id, c.clause_number, c.title AS clause_title,
                           c.content, c.page_number,
                           d.title AS standard_title, d.code AS standard_code
                    FROM clauses c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.doc_id = :doc_id"""),
            {"doc_id": doc_id}
        ).fetchall()
    finally:
        conn2.close()

    if clause_rows:
        contents = [r.content for r in clause_rows]
        embeddings = gen_embeddings(contents)
        for row, emb in zip(clause_rows, embeddings):
            upsert_clause({
                "id": row.id,
                "doc_id": row.doc_id,
                "clause_number": row.clause_number or "",
                "clause_title": row.clause_title or "",
                "content": row.content,
                "page_number": row.page_number or 0,
                "standard_code": row.standard_code or "",
                "standard_title": row.standard_title or "",
                "content_embedding": emb,
            })
        logger.info("Synced %d clauses to Typesense for doc %d", len(clause_rows), doc_id)
except Exception as e:
    logger.warning("Typesense sync failed for doc %d: %s (non-fatal)", doc_id, e)
```

- [ ] **Step 2: 在 feedback.py 的 update_clause_vector 之后追加 Typesense 同步**

在 `feedback.py` 中 `update_clause_vector(feedback.clause_id, req.corrected_content)` 之后，添加：

```python
# Sync corrected content to Typesense
try:
    from app.services.typesense_service import upsert_clause
    from app.services.vector_service import embed_texts as gen_embeddings
    conn2 = get_connection()
    try:
        row = conn2.execute(
            text("""SELECT c.id, c.doc_id, c.clause_number, c.title AS clause_title,
                           c.content, c.page_number,
                           d.title AS standard_title, d.code AS standard_code
                    FROM clauses c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.id = :cid"""),
            {"cid": feedback.clause_id}
        ).fetchone()
    finally:
        conn2.close()

    if row:
        emb = gen_embeddings([row.content])[0]
        upsert_clause({
            "id": row.id,
            "doc_id": row.doc_id,
            "clause_number": row.clause_number or "",
            "clause_title": row.clause_title or "",
            "content": row.content,
            "page_number": row.page_number or 0,
            "standard_code": row.standard_code or "",
            "standard_title": row.standard_title or "",
            "content_embedding": emb,
        })
except Exception as e:
    logger.warning("Typesense sync after correction failed: %s (non-fatal)", e)
```

- [ ] **Step 3: Commit**

```bash
git add app/routers/documents.py app/routers/feedback.py
git commit -m "feat: sync clauses to Typesense after OCR and content correction"
```
