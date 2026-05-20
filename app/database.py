import logging
from sqlalchemy import (
    MetaData, Table, Column, Integer, String, Text, DateTime,
    create_engine, ForeignKey, text as sa_text
)
from sqlalchemy.sql import func

from app import config

logger = logging.getLogger(__name__)

_engine = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(
            config.DATABASE_URL,
            pool_size=10,
            max_overflow=20,
            pool_pre_ping=True,
            pool_recycle=3600,
        )
    return _engine


def get_connection():
    return get_engine().connect()


# ── 表定义 ──

metadata = MetaData()

users = Table(
    "users", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("username", String(255), unique=True, nullable=False),
    Column("password_hash", Text, nullable=False),
    Column("role", String(50), nullable=False, server_default="user"),
    Column("created_at", DateTime, server_default=func.now()),
)

documents = Table(
    "documents", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("title", String(255), nullable=False),
    Column("code", String(255)),
    Column("description", Text),
    Column("filename", String(255)),
    Column("file_path", Text),
    Column("file_hash", String(64)),
    Column("page_count", Integer, server_default=sa_text("0")),
    Column("pages_total", Integer, server_default=sa_text("0")),
    Column("pages_processed", Integer, server_default=sa_text("0")),
    Column("pages_md", Text),                            # JSON array of per-page markdown
    Column("pages_reviewed", Integer, server_default=sa_text("0")),
    Column("status", String(50), server_default=sa_text("'pending'")),
    Column("created_at", DateTime, server_default=func.now()),
)

clauses = Table(
    "clauses", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("clause_number", String(100)),
    Column("title", String(255)),
    Column("clause_title", String(255)),
    Column("content", Text, nullable=False),
    Column("page_number", Integer),
    Column("section_path", String(255)),
    Column("standard_code", String(50)),
    Column("chapter_title", String(200)),
    Column("clause_type", String(20), server_default=sa_text("'normal'")),
    Column("mandatory_type", String(15)),
    Column("keywords", Text),
    Column("auto_keywords", Text),
    Column("is_corrected", Integer, server_default=sa_text("0")),
    Column("created_at", DateTime, server_default=func.now()),
)

figures = Table(
    "figures", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("page_number", Integer, nullable=False),
    Column("bbox_json", Text, nullable=False),
    Column("caption", Text),
    Column("image_path", Text),
    Column("figure_type", String(20), server_default=sa_text("'figure'")),
    Column("created_at", DateTime, server_default=func.now()),
)

vss_clauses = Table(
    "vss_clauses", metadata,
    Column("clause_id", Integer, ForeignKey("clauses.id", ondelete="CASCADE"), primary_key=True),
    Column("embedding", Text, nullable=False),
)

feedbacks = Table(
    "feedbacks", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("clause_id", Integer, ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("page_number", Integer),
    Column("bbox_json", Text),
    Column("description", Text, nullable=False),
    Column("correction", Text),
    Column("status", String(50), server_default=sa_text("'pending'")),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="SET NULL")),
    Column("admin_id", Integer, ForeignKey("users.id")),
    Column("admin_note", Text),
    Column("created_at", DateTime, server_default=func.now()),
    Column("processed_at", DateTime),
)

standard_assets = Table(
    "standard_assets", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("asset_type", String(20), nullable=False),  # 'figure', 'table', 'equation'
    Column("local_id", String(50), nullable=False),
    Column("caption", String(500)),
    Column("content", Text),
    Column("image_path", Text),
    Column("page_number", Integer),
    Column("bbox_json", Text),
    Column("created_at", DateTime, server_default=func.now()),
)

clause_reviews = Table(
    "clause_reviews", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("clause_id", Integer, ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("reviewer_id", Integer, ForeignKey("users.id", ondelete="SET NULL")),
    Column("status", String(20), server_default=sa_text("'pending'")),
    Column("started_at", DateTime),
    Column("completed_at", DateTime),
    Column("version", Integer, server_default=sa_text("1")),
)

review_comments = Table(
    "review_comments", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("clause_id", Integer, ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False),
    Column("reviewer_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("comment_type", String(20), server_default=sa_text("'general'")),
    Column("target_text", String(500)),
    Column("suggestion", Text),
    Column("resolved", Integer, server_default=sa_text("0")),
    Column("created_at", DateTime, server_default=func.now()),
)

review_audit_log = Table(
    "review_audit_log", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("clause_id", Integer, ForeignKey("clauses.id", ondelete="SET NULL")),
    Column("actor_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("action", String(50), nullable=False),
    Column("old_status", String(20)),
    Column("new_status", String(20)),
    Column("note", Text),
    Column("created_at", DateTime, server_default=func.now()),
)

ocr_jobs = Table(
    "ocr_jobs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("stage", String(30), nullable=False),
    Column("status", String(20), nullable=False),
    Column("error_message", Text),
    Column("started_at", DateTime),
    Column("completed_at", DateTime),
)


def init_db():
    metadata.create_all(get_engine())
    _ensure_indexes()
    _ensure_columns()


def _ensure_indexes():
    """Ensure indexes exist (create_all handles most, but some need extra care)."""
    conn = get_connection()
    try:
        from sqlalchemy import inspect
        inspector = inspect(get_engine())

        for table, idx_name, cols in [
            ("clauses", "idx_clauses_doc_id", ["doc_id"]),
            ("figures", "idx_figures_doc_id", ["doc_id"]),
            ("feedbacks", "idx_feedbacks_clause_id", ["clause_id"]),
            ("feedbacks", "idx_feedbacks_doc_id", ["doc_id"]),
            ("feedbacks", "idx_feedbacks_status", ["status"]),
        ]:
            existing = inspector.get_indexes(table)
            if not any(idx["name"] == idx_name for idx in existing):
                cols_str = ", ".join(cols)
                try:
                    conn.execute(sa_text(
                        f"CREATE INDEX {idx_name} ON {table} ({cols_str})"
                    ))
                except Exception:
                    logger.warning("Index %s may already exist on %s", idx_name, table)
        conn.commit()
    finally:
        conn.close()


def _ensure_columns():
    """Ensure extra columns exist on existing tables (schema migrations)."""
    from sqlalchemy import inspect
    engine = get_engine()
    inspector = inspect(engine)

    # ── clauses: is_corrected ──
    clauses_cols = [col["name"] for col in inspector.get_columns("clauses")]
    if "is_corrected" not in clauses_cols:
        conn = get_connection()
        try:
            conn.execute(sa_text(
                "ALTER TABLE clauses ADD COLUMN is_corrected TINYINT(1) DEFAULT 0"
            ))
            conn.commit()
        except Exception as e:
            logger.warning("Failed to add is_corrected: %s", e)
        finally:
            conn.close()

    # ── clauses: new OCR redesign fields ──
    inspector = inspect(engine)
    clauses_cols = [col["name"] for col in inspector.get_columns("clauses")]
    conn = get_connection()
    try:
        for col_name, col_def in [
            ("standard_code", "VARCHAR(50)"),
            ("chapter_title", "VARCHAR(200)"),
            ("clause_title", "VARCHAR(200)"),
            ("clause_type", "VARCHAR(20) DEFAULT 'normal'"),
            ("mandatory_type", "VARCHAR(15)"),
            ("keywords", "TEXT"),
            ("auto_keywords", "TEXT"),
        ]:
            if col_name not in clauses_cols:
                try:
                    conn.execute(sa_text(
                        f"ALTER TABLE clauses ADD COLUMN {col_name} {col_def}"
                    ))
                    conn.commit()
                except Exception as e:
                    logger.warning("Failed to add column %s on clauses: %s", col_name, e)
                    conn.rollback()
    finally:
        conn.close()

    # ── clauses: md_offset, md_length ──
    inspector = inspect(engine)
    clauses_cols = [col["name"] for col in inspector.get_columns("clauses")]
    conn = get_connection()
    try:
        for col_name, col_def in [
            ("md_offset", "INT DEFAULT NULL"),
            ("md_length", "INT DEFAULT NULL"),
        ]:
            if col_name not in clauses_cols:
                try:
                    conn.execute(sa_text(
                        f"ALTER TABLE clauses ADD COLUMN {col_name} {col_def}"
                    ))
                    conn.commit()
                except Exception as e:
                    logger.warning("Failed to add column %s on clauses: %s", col_name, e)
                    conn.rollback()
    finally:
        conn.close()

    # ── documents: file_hash, pages_total, pages_processed ──
    doc_cols = [col["name"] for col in inspector.get_columns("documents")]
    conn = get_connection()
    try:
        for col_name, col_def in [
            ("file_hash", "VARCHAR(64)"),
            ("pages_total", "INTEGER DEFAULT 0"),
            ("pages_processed", "INTEGER DEFAULT 0"),
        ]:
            if col_name not in doc_cols:
                try:
                    conn.execute(sa_text(
                        f"ALTER TABLE documents ADD COLUMN {col_name} {col_def}"
                    ))
                    conn.commit()
                except Exception as e:
                    logger.warning("Failed to add column %s on documents: %s", col_name, e)
                    conn.rollback()
    finally:
        conn.close()

    # ── documents: content_md, md_status ──
    doc_cols = [col["name"] for col in inspector.get_columns("documents")]
    conn = get_connection()
    try:
        for col_name, col_def in [
            ("content_md", "MEDIUMTEXT"),
            ("md_status", "VARCHAR(20) DEFAULT 'pending'"),
        ]:
            if col_name not in doc_cols:
                try:
                    conn.execute(sa_text(
                        f"ALTER TABLE documents ADD COLUMN {col_name} {col_def}"
                    ))
                    conn.commit()
                except Exception as e:
                    logger.warning("Failed to add column %s on documents: %s", col_name, e)
                    conn.rollback()
    finally:
        conn.close()

    # ── documents: review_state, page_map ──
    doc_cols = [col["name"] for col in inspector.get_columns("documents")]
    conn = get_connection()
    try:
        for col_name, col_def in [
            ("review_state", "TEXT"),
            ("page_map", "TEXT"),
        ]:
            if col_name not in doc_cols:
                try:
                    conn.execute(sa_text(
                        f"ALTER TABLE documents ADD COLUMN {col_name} {col_def}"
                    ))
                    conn.commit()
                except Exception as e:
                    logger.warning("Failed to add column %s on documents: %s", col_name, e)
                    conn.rollback()
    finally:
        conn.close()

    # ── documents: pages_md, pages_reviewed ──
    doc_cols = [col["name"] for col in inspector.get_columns("documents")]
    conn = get_connection()
    try:
        for col_name, col_def in [
            ("pages_md", "MEDIUMTEXT"),
            ("pages_reviewed", "INTEGER DEFAULT 0"),
        ]:
            if col_name not in doc_cols:
                try:
                    conn.execute(sa_text(
                        f"ALTER TABLE documents ADD COLUMN {col_name} {col_def}"
                    ))
                    conn.commit()
                except Exception as e:
                    logger.warning("Failed to add column %s on documents: %s", col_name, e)
                    conn.rollback()
    finally:
        conn.close()

    # ── Ensure figures table exists (for databases created before this schema) ──
    if not inspector.has_table("figures"):
        metadata.tables["figures"].create(engine)

    # ── documents: code_normalized, md_path, review_state, indexed_at ──
    inspector = inspect(engine)
    doc_cols = [col["name"] for col in inspector.get_columns("documents")]
    conn = get_connection()
    try:
        for col_name, col_def in [
            ("code_normalized", "VARCHAR(100)"),
            ("md_path", "VARCHAR(500)"),
            ("review_state", "VARCHAR(20) DEFAULT 'pending'"),
            ("indexed_at", "DATETIME"),
        ]:
            if col_name not in doc_cols:
                try:
                    conn.execute(sa_text(f"ALTER TABLE documents ADD COLUMN {col_name} {col_def}"))
                    conn.commit()
                except Exception as e:
                    logger.warning("Failed to add column %s on documents: %s", col_name, e)
                    conn.rollback()
    finally:
        conn.close()

    # ── documents: doc_type ──
    inspector = inspect(engine)
    doc_cols = [col["name"] for col in inspector.get_columns("documents")]
    conn = get_connection()
    try:
        if "doc_type" not in doc_cols:
            try:
                conn.execute(sa_text(
                    "ALTER TABLE documents ADD COLUMN doc_type VARCHAR(50) NOT NULL DEFAULT '规范'"
                ))
                conn.commit()
            except Exception as e:
                logger.warning("Failed to add doc_type on documents: %s", e)
                conn.rollback()
    finally:
        conn.close()
