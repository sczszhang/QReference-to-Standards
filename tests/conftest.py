"""Test fixtures for integration tests.

Uses MySQL (via SQLAlchemy) for testing — requires a running MySQL
and the knowledge_base_test database.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Generator
from unittest.mock import patch, MagicMock

import pytest
from sqlalchemy import text

# Mock heavy external packages that aren't installed
sys.modules["fitz"] = MagicMock()
sys.modules["paddleocr"] = MagicMock()
sys.modules["sentence_transformers"] = MagicMock()


TEST_DB = "knowledge_base_test"


def _clear_tables():
    """Truncate all tables in test DB in FK-safe order."""
    from app.database import get_connection
    conn = get_connection()
    try:
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for tbl in ("feedbacks", "figures", "vss_clauses", "clauses", "documents", "users"):
            conn.execute(text(f"TRUNCATE TABLE {tbl}"))
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def test_env() -> Generator[None, None, None]:
    """Use MySQL test DB + temp upload dir for each test."""
    tmpdir = tempfile.mkdtemp()
    test_upload_dir = Path(tmpdir) / "uploads"
    test_upload_dir.mkdir(parents=True, exist_ok=True)

    with patch("app.config.DB_NAME", TEST_DB), \
         patch("app.config.SECRET_KEY", "test-secret-key-for-testing"):
        # Force DATABASE_URL to be rebuilt with the test DB name
        import app.config as cfg
        db_password = os.environ.get("DB_PASSWORD") or cfg.DB_PASSWORD
        pw_part = f":{db_password}" if db_password else ""
        test_db_url = f"mysql+pymysql://{cfg.DB_USER}{pw_part}@{cfg.DB_HOST}:{cfg.DB_PORT}/{TEST_DB}?charset=utf8mb4"
        with patch("app.config.DATABASE_URL", test_db_url):
            with patch("app.config.UPLOAD_DIR", test_upload_dir):
                # Reset engine so it re-creates with the test DB URL
                import app.database
                app.database._engine = None

                # Re-init DB (create all tables) — idempotent
                app.database.init_db()
                _clear_tables()

                # Patch documents.UPLOAD_DIR since it's imported at module level
                import app.routers.documents
                orig_doc_upload = app.routers.documents.UPLOAD_DIR
                app.routers.documents.UPLOAD_DIR = test_upload_dir

                yield

                app.routers.documents.UPLOAD_DIR = orig_doc_upload

    shutil.rmtree(tmpdir, ignore_errors=True)


@pytest.fixture
def client() -> Generator:
    """FastAPI TestClient with mocked heavy dependencies."""
    from app.services import ocr_service, vector_service

    with patch.object(ocr_service, "start_paddle_worker") as mock_start:
        with patch.object(ocr_service, "_call_paddle") as mock_call:
            mock_call.return_value = {
                "page_number": 1,
                "text_blocks": [],
                "layout_regions": [],
                "error": None,
            }

            with patch.object(vector_service, "SentenceTransformer") as mock_st:
                mock_vec = MagicMock()
                mock_vec.tolist.return_value = [0.1] * 768
                mock_st_instance = MagicMock()
                mock_st_instance.encode.return_value = mock_vec
                mock_st.return_value = mock_st_instance

                from app.main import app

                # Re-initialize DB (startup event already ran, but engine was patched after)
                from app.database import init_db
                init_db()
                _clear_tables()

                from fastapi.testclient import TestClient
                with TestClient(app) as c:
                    yield c


# ── Auth / data helpers ──

@pytest.fixture
def admin_token(client) -> str:
    """Seed admin user, login, return JWT."""
    import bcrypt
    from app.database import get_connection

    conn = get_connection()
    pw_hash = bcrypt.hashpw(b"admin123", bcrypt.gensalt()).decode()
    conn.execute(
        text("INSERT INTO users (username, password_hash, role) VALUES (:username, :pw_hash, :role)"),
        {"username": "testadmin", "pw_hash": pw_hash, "role": "admin"}
    )
    conn.commit()
    conn.close()

    resp = client.post("/api/auth/login", json={
        "username": "testadmin", "password": "admin123"
    })
    assert resp.status_code == 200
    return resp.json()["access_token"]


@pytest.fixture
def user_token(client) -> str:
    """Register a regular user, return JWT."""
    resp = client.post("/api/auth/register", json={
        "username": "testuser", "password": "user123"
    })
    assert resp.status_code == 200
    return resp.json()["access_token"]


@pytest.fixture
def auth_header(admin_token: str) -> dict:
    return {"Authorization": f"Bearer {admin_token}"}
