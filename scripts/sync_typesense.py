#!/usr/bin/env python3
"""Sync clauses from MySQL to Typesense.

Usage:
    python scripts/sync_typesense.py --rebuild    # Full rebuild (drops & recreates collection)
    python scripts/sync_typesense.py              # Incremental: upsert all clauses
    python scripts/sync_typesense.py --dry-run    # Preview without writing
"""

import argparse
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
    """Drop and recreate the Typesense collection. Return a fresh client."""
    from app import config
    from app.services.typesense_service import get_client, get_client as _fresh

    try:
        client.collections[config.TYPESENSE_COLLECTION].delete()
        logger.info("Deleted existing collection")
    except Exception:
        pass  # may not exist yet

    # Force re-initialization to recreate the collection
    return _fresh()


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
        client = rebuild_collection(client)

    clauses = fetch_all_clauses()
    if not clauses:
        logger.info("No clauses found in database")
        return

    clauses = generate_embeddings(clauses)
    sync(client, clauses, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
