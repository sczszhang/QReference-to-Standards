"""Re-index 范文 chunks into QMD with correct doc_type."""
import sys, json, logging
sys.path.insert(0, '.')
from app.database import get_connection
from app.services.document_indexer import DocumentIndexer
from sqlalchemy import text

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("reindex")

# Step 1: Get all 范文 chunks from DB
conn = get_connection()
rows = conn.execute(text("""
    SELECT ch.chunk_id, ch.doc_id, ch.text, ch.metadata_json,
           d.doc_type, COALESCE(d.code_normalized, CONCAT('DOC-', d.id)) AS doc_code
    FROM chunks ch
    JOIN documents d ON d.id = ch.doc_id
    WHERE d.doc_type = '范文'
    ORDER BY d.id, ch.chunk_index
""")).fetchall()
conn.close()

logger.info("范文 chunks in DB: %d", len(rows))

# Group by doc_code
from collections import OrderedDict
docs = OrderedDict()
for r in rows:
    dc = r.doc_code
    if dc not in docs:
        docs[dc] = {"doc_type": r.doc_type, "chunks": []}
    meta = json.loads(r.metadata_json or "{}")
    docs[dc]["chunks"].append({
        "chunk_id": r.chunk_id,
        "text": r.text or "",
        "clause_number": meta.get("clause_number", ""),
        "clause_title": meta.get("clause_title", ""),
        "section_path": meta.get("section_path", ""),
        "chapter_title": meta.get("chapter_title", ""),
        "chunk_index": meta.get("chunk_index", 0),
        "total_chunks": meta.get("total_chunks", 1),
        "page_number": meta.get("page_number"),
    })

logger.info("范文 documents to index: %d", len(docs))

# Step 2: List what's currently in QMD
indexer = DocumentIndexer()
client, collection = indexer._ensure_client()
existing = collection.list_documents()
logger.info("QMD total documents before: %d", len(existing))

# Step 3: Index 范文 chunks one doc at a time
ok = failed = 0
total_chunks = 0
for doc_code, info in docs.items():
    try:
        # Remove old entries for this doc (if any)
        old_count = indexer.remove_document_chunks(doc_code)
        if old_count:
            logger.info("  Removed %d old QMD entries for %s", old_count, doc_code)

        chunks = info["chunks"]
        indexer.index_chunks(chunks, doc_code, "范文")
        total_chunks += len(chunks)
        ok += 1
        if ok % 20 == 0:
            logger.info("Progress: %d/%d docs indexed", ok, len(docs))
    except Exception as e:
        failed += 1
        logger.error("Failed %s (%s chunks): %s", doc_code, len(info["chunks"]), e)

logger.info("Indexed: %d docs / %d chunks, failed: %d", ok, total_chunks, failed)

# Step 4: Verify
after = collection.list_documents()
logger.info("QMD total documents after: %d", len(after))

# Search for 范文
results = indexer.search_chunks('的', top_k=500)
from collections import Counter
c = Counter(r['doc_type'] for r in results)
logger.info("QMD doc_type distribution after reindex: %s", dict(c))
