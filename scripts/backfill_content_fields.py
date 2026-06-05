"""为 clauses 表增加 content_text / content_html 字段，从 content_md 回填。"""
import re
import sys
import logging

from sqlalchemy import text

sys.path.insert(0, '.')
from app.database import get_connection
from app.services.clause_splitter import split_by_headings

logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
logger = logging.getLogger(__name__)

_HTML_TAG_RE = re.compile(r'<[^>]+>')
_WS_RE = re.compile(r'\s+')


def strip_html(text: str) -> str:
    text = _HTML_TAG_RE.sub('', text)
    text = _WS_RE.sub(' ', text)
    return text.strip()


def has_html_table(text: str) -> bool:
    return '<table' in text or '<tr' in text or '<td' in text


def main():
    conn = get_connection()
    try:
        # 1. Add columns if not exist
        existing_cols = [c[0] for c in conn.execute(text("SHOW COLUMNS FROM clauses")).fetchall()]
        if 'content_text' not in existing_cols:
            conn.execute(text("ALTER TABLE clauses ADD COLUMN content_text TEXT AFTER content"))
            logger.info("Added column: content_text")
        if 'content_html' not in existing_cols:
            conn.execute(text("ALTER TABLE clauses ADD COLUMN content_html TEXT AFTER content_text"))
            logger.info("Added column: content_html")
        conn.commit()

        # 2. Get all docs that have clauses
        doc_ids = [r[0] for r in conn.execute(text("""
            SELECT DISTINCT d.id FROM documents d
            JOIN clauses c ON c.doc_id = d.id
            WHERE d.content_md IS NOT NULL AND d.content_md != ''
            ORDER BY d.id
        """)).fetchall()]
        logger.info(f"找到 {len(doc_ids)} 个有 content_md 的文档")

        total_clauses = 0
        matched = 0
        html_found = 0

        for doc_id in doc_ids:
            row = conn.execute(
                text("SELECT content_md FROM documents WHERE id = :id"),
                {"id": doc_id}
            ).fetchone()
            content_md = row[0]

            # Re-split by headings
            segments = split_by_headings(content_md)

            # Get existing clauses for this doc
            clauses = conn.execute(
                text("""
                    SELECT id, clause_number, clause_title, content
                    FROM clauses WHERE doc_id = :doc_id
                    ORDER BY id
                """),
                {"doc_id": doc_id}
            ).fetchall()

            total_clauses += len(clauses)

            # Match segments to clauses by clause_number, then by position
            # Build a dict: clause_number -> list of (index, segment)
            seg_by_num = {}
            for si, seg in enumerate(segments):
                num = seg.get('clause_number') or ''
                seg_by_num.setdefault(num, []).append((si, seg))

            used_seg_indices = set()

            for cl in clauses:
                cid, cnum, ctitle, ccontent = cl

                # Determine content_text: clean version of current content
                content_text = ccontent

                # Find matching segment
                matched_seg = None
                candidates = seg_by_num.get(cnum or '', [])
                if len(candidates) == 1:
                    matched_seg = candidates[0][1]
                    used_seg_indices.add(candidates[0][0])
                elif len(candidates) > 1:
                    # Try to match by title
                    for si, seg in candidates:
                        if si not in used_seg_indices:
                            seg_title = seg.get('clause_title', '') or seg.get('title', '')
                            if ctitle and seg_title and ctitle.strip() == seg_title.strip():
                                matched_seg = seg
                                used_seg_indices.add(si)
                                break
                    # Fallback: use first unused
                    if matched_seg is None:
                        for si, seg in candidates:
                            if si not in used_seg_indices:
                                matched_seg = seg
                                used_seg_indices.add(si)
                                break

                if matched_seg:
                    # Original segment content (may contain HTML)
                    content_html = matched_seg.get('content', '')
                    if has_html_table(content_html):
                        html_found += 1
                    else:
                        content_html = None  # No HTML → store NULL
                    matched += 1
                else:
                    content_html = None

                conn.execute(
                    text("UPDATE clauses SET content_text = :ct, content_html = :ch WHERE id = :id"),
                    {"ct": content_text, "ch": content_html, "id": cid}
                )

            logger.info(f"  文档 {doc_id}: {len(clauses)} 条条款, 匹配 {len([c for c in clauses if True])} 条")

        conn.commit()
        logger.info(f"完成: 共 {total_clauses} 条条款, 匹配 {matched} 条, 含 HTML 表格 {html_found} 条")

        # 3. Verify
        remaining = conn.execute(text("""
            SELECT COUNT(*) FROM clauses WHERE content_text IS NULL
        """)).scalar()
        logger.info(f"content_text 为 NULL 的条款数: {remaining}")

        html_count = conn.execute(text("""
            SELECT COUNT(*) FROM clauses WHERE content_html IS NOT NULL
        """)).scalar()
        logger.info(f"content_html 非空的条款数: {html_count}")

    finally:
        conn.close()


if __name__ == '__main__':
    main()
