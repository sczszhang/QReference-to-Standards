"""Typesense search service for surveying standards knowledge base.

Provides hybrid (vector + full-text) search with field weights,
highlighting, and automatic fallback to MySQL vector search.
"""

import json
import logging
from dataclasses import dataclass
from typing import Optional, List, Dict, Any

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
        client.collections[config.TYPESENSE_COLLECTION].retrieve()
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


def get_client() -> Optional[typesense.Client]:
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
        "min_score": config.MIN_SCORE,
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
            score=round(hit.get("text_match_info", {}).get("score", 0) / 1e6, 4),  # Typesense raw score → 0-1 range
            highlight_snippet=highlight.get("snippet", ""),
            highlight_standard=highlight.get("standard_number", ""),
            highlight_clause=highlight.get("clause_number", ""),
        ))
    return results


def _extract_highlight(hit: dict) -> Dict[str, str]:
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
