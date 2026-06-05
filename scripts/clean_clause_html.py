"""去除 clauses 表中 HTML 标签，重新生成向量嵌入。"""
import re
import logging
import json

import numpy as np
from sqlalchemy import text

import sys
sys.path.insert(0, '.')

from app.database import get_connection
from app.services.vector_service import embed_texts

logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
logger = logging.getLogger(__name__)

_HTML_TAG_RE = re.compile(r'<[^>]+>')
_WHITESPACE_RE = re.compile(r'\s+')


def strip_html(text: str) -> str:
    text = _HTML_TAG_RE.sub('', text)
    text = _WHITESPACE_RE.sub(' ', text)
    text = text.strip()
    return text


def main():
    conn = get_connection()
    try:
        # 查找包含 HTML 标签的条款
        rows = conn.execute(text("""
            SELECT c.id, c.content
            FROM clauses c
            WHERE c.content LIKE '%<table%' OR c.content LIKE '%<tr%' OR c.content LIKE '%<td%'
            ORDER BY c.id
        """)).fetchall()

        logger.info(f"找到 {len(rows)} 条包含 HTML 的条款")

        for r in rows:
            clause_id = r[0]
            original = r[1]
            cleaned = strip_html(original)

            if len(cleaned) < 20:
                logger.warning(f"  跳过 clause {clause_id}: 清理后内容过短")
                continue

            # 更新 clauses 表
            conn.execute(
                text("UPDATE clauses SET content = :content WHERE id = :id"),
                {"content": cleaned, "id": clause_id}
            )

            logger.info(f"  clause {clause_id}: 已清理 HTML ({len(original)} → {len(cleaned)} 字符)")
            logger.info("  注意：向量索引需通过 rebuild-vectors 端点重建")

        conn.commit()
        logger.info("完成!")

        # 验证
        cnt = conn.execute(text("""
            SELECT COUNT(*) FROM clauses
            WHERE (content LIKE '%<table%' OR content LIKE '%<tr%' OR content LIKE '%<td%')
        """)).scalar()
        logger.info(f"剩余含 HTML 的条款数: {cnt}")

    finally:
        conn.close()


if __name__ == '__main__':
    main()
