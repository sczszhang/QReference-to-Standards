"""一次性脚本：删除条款审核功能遗留的 3 张表（clause_reviews / review_comments / review_audit_log）。

用法：
    python scripts/drop_review_tables.py            # 真实执行
    python scripts/drop_review_tables.py --dry-run  # 仅打印
"""
import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

from sqlalchemy import text

from app.database import get_connection

TABLES = ["review_audit_log", "review_comments", "clause_reviews"]


def drop(dry_run: bool = False) -> int:
    conn = get_connection()
    dropped = 0
    try:
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for tbl in TABLES:
            logger.info("DROP TABLE IF EXISTS %s%s", tbl, " (dry-run)" if dry_run else "")
            if dry_run:
                continue
            conn.execute(text(f"DROP TABLE IF EXISTS {tbl}"))
            dropped += 1
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        conn.commit()
    finally:
        conn.close()
    logger.info("Done. dropped=%d (%s)", dropped, "dry-run" if dry_run else "committed")
    return dropped


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    drop(dry_run=args.dry_run)
