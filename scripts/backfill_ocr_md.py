"""一次性补丁：把已 OCR 但未落盘的文档 content_md 写到 data/standards/{code}/{code}.md，
并回填 documents.code_normalized 与 documents.md_path。

用法：
    python scripts/backfill_ocr_md.py            # 实际执行
    python scripts/backfill_ocr_md.py --dry-run  # 只打印，不写盘
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import argparse
import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

from sqlalchemy import text

from app import config
from app.database import get_connection
from app.services.ocr_pipeline import normalize_code


def backfill(dry_run: bool = False) -> int:
    conn = get_connection()
    try:
        rows = conn.execute(text(
            "SELECT id, code, code_normalized, md_path, content_md FROM documents "
            "WHERE content_md IS NOT NULL AND LENGTH(content_md) > 0"
        )).fetchall()

        processed = 0
        skipped = 0
        for r in rows:
            if r.md_path:
                from pathlib import Path
                if Path(r.md_path).exists():
                    skipped += 1
                    continue

            code_norm = r.code_normalized or normalize_code(r.code or f"DOC-{r.id}")
            doc_dir = config.STANDARDS_DIR / code_norm
            md_path = doc_dir / f"{code_norm}.md"

            logger.info("doc id=%d code=%r → %s (size=%d)", r.id, r.code, md_path, len(r.content_md))
            if dry_run:
                processed += 1
                continue

            doc_dir.mkdir(parents=True, exist_ok=True)
            md_path.write_text(r.content_md, encoding="utf-8")
            conn.execute(
                text("UPDATE documents SET code_normalized = :code, md_path = :path WHERE id = :id"),
                {"code": code_norm, "path": str(md_path), "id": r.id}
            )
            conn.commit()
            processed += 1

        logger.info("Done. processed=%d skipped=%d (%s)", processed, skipped,
                    "dry-run" if dry_run else "committed")
        return processed
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写盘也不改库")
    args = parser.parse_args()
    backfill(dry_run=args.dry_run)
