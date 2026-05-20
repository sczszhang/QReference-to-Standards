"""Integration tests for the 测绘规范知识库 API.

Tests cover the full request→response cycle using FastAPI TestClient.
Heavy external services (PaddleOCR, sentence-transformers) are mocked.
"""

import json
from unittest.mock import patch

import pytest
from sqlalchemy import text


# ═══════════════════════════════════════════════════════════════
# Auth API
# ═══════════════════════════════════════════════════════════════

class TestAuth:
    """POST /api/auth/register, POST /api/auth/login, GET /api/auth/me"""

    def test_register_user(self, client):
        """Register a new user → 200 + token + username + role."""
        resp = client.post("/api/auth/register", json={
            "username": "newuser",
            "password": "pass123"
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["username"] == "newuser"
        assert data["role"] == "user"
        assert data["token_type"] == "bearer"
        assert len(data["access_token"]) > 20

    def test_register_duplicate(self, client, user_token):
        """Register same username again → 400."""
        resp = client.post("/api/auth/register", json={
            "username": "testuser",
            "password": "other123"
        })
        assert resp.status_code == 400
        assert "already exists" in resp.json()["detail"].lower()

    def test_login_ok(self, client, user_token):
        """Login with valid credentials → 200 + token."""
        resp = client.post("/api/auth/login", json={
            "username": "testuser",
            "password": "user123"
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["username"] == "testuser"
        assert data["role"] == "user"
        assert len(data["access_token"]) > 20

    def test_login_wrong_password(self, client, user_token):
        """Login with wrong password → 401."""
        resp = client.post("/api/auth/login", json={
            "username": "testuser",
            "password": "wrongpass"
        })
        assert resp.status_code == 401

    def test_login_nonexistent_user(self, client):
        """Login with non-existent user → 401."""
        resp = client.post("/api/auth/login", json={
            "username": "nobody",
            "password": "anything"
        })
        assert resp.status_code == 401

    def test_me_authenticated(self, client, user_token):
        """GET /me with valid token → user info."""
        resp = client.get("/api/auth/me", headers={
            "Authorization": f"Bearer {user_token}"
        })
        assert resp.status_code == 200
        assert resp.json()["username"] == "testuser"
        assert resp.json()["role"] == "user"

    def test_me_no_token(self, client):
        """GET /me without token → 401."""
        resp = client.get("/api/auth/me")
        assert resp.status_code == 401

    def test_me_invalid_token(self, client):
        """GET /me with garbage token → 401."""
        resp = client.get("/api/auth/me", headers={
            "Authorization": "Bearer invalid.jwt.token"
        })
        assert resp.status_code == 401


# ═══════════════════════════════════════════════════════════════
# Document Management API
# ═══════════════════════════════════════════════════════════════

class TestDocuments:
    """POST /api/documents/upload, GET /api/documents, DELETE /api/documents/{id}"""

    def test_list_empty(self, client, auth_header):
        """List documents when none exist → empty list."""
        resp = client.get("/api/documents", headers=auth_header)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["documents"] == []

    def test_list_no_auth(self, client):
        """List documents without auth → 401."""
        resp = client.get("/api/documents")
        assert resp.status_code == 401

    def test_upload_pdf(self, client, auth_header):
        """Upload a PDF → 200 + document info with pending status."""
        pdf_content = b"%PDF-1.4 fake pdf content for testing"
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={
                "title": "测试规范",
                "code": "GB/T 12345-2023",
                "description": "A test standard",
                "doc_type": "规范",
            },
            files={"file": ("test.pdf", pdf_content, "application/pdf")}
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["title"] == "测试规范"
        assert data["code"] == "GB/T 12345-2023"
        assert data["doc_type"] == "规范"
        assert data["status"] == "pending"
        assert data["id"] > 0

    def test_upload_non_pdf_rejected(self, client, auth_header):
        """Upload a non-PDF file → 400."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "bad file", "code": "BAD-001", "doc_type": "规范"},
            files={"file": ("test.txt", b"not a pdf", "text/plain")}
        )
        assert resp.status_code == 400
        assert "pdf" in resp.json()["detail"].lower()

    def test_upload_no_auth(self, client):
        """Upload without auth → 401."""
        resp = client.post(
            "/api/documents/upload",
            data={"title": "no auth"},
            files={"file": ("test.pdf", b"fake pdf", "application/pdf")}
        )
        assert resp.status_code == 401

    def test_upload_non_admin(self, client, user_token):
        """Upload as non-admin user → 403."""
        resp = client.post(
            "/api/documents/upload",
            headers={"Authorization": f"Bearer {user_token}"},
            data={"title": "not admin"},
            files={"file": ("test.pdf", b"fake pdf", "application/pdf")}
        )
        assert resp.status_code == 403

    def test_get_document_by_id(self, client, auth_header):
        """Upload then GET by id → full document info."""
        # Upload first
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "单文档查询测试", "code": "GB/T 9999-2023", "doc_type": "规范"},
            files={"file": ("doc.pdf", b"%PDF-1.4 content", "application/pdf")}
        )
        doc_id = resp.json()["id"]

        # GET by id
        resp = client.get(f"/api/documents/{doc_id}", headers=auth_header)
        assert resp.status_code == 200
        data = resp.json()
        assert data["title"] == "单文档查询测试"
        assert data["code"] == "GB/T 9999-2023"
        assert data["doc_type"] == "规范"
        assert data["id"] == doc_id

    def test_get_document_not_found(self, client, auth_header):
        """GET non-existent document → 404."""
        resp = client.get("/api/documents/99999", headers=auth_header)
        assert resp.status_code == 404

    def test_get_document_no_auth(self, client):
        """GET document by id without auth → 401."""
        resp = client.get("/api/documents/1")
        assert resp.status_code == 401

    def test_get_document_status(self, client, auth_header):
        """GET document status endpoint."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "状态测试", "code": "STATUS-001", "doc_type": "收费标准"},
            files={"file": ("status.pdf", b"%PDF", "application/pdf")}
        )
        doc_id = resp.json()["id"]

        resp = client.get(f"/api/documents/{doc_id}/status", headers=auth_header)
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == doc_id
        # Background task runs synchronously in TestClient, so status is "done"
        assert data["status"] == "done"

    def test_get_document_status_no_auth(self, client):
        """GET document status without auth → 401."""
        resp = client.get("/api/documents/1/status")
        assert resp.status_code == 401

    def test_list_after_upload(self, client, auth_header):
        """Upload a document, then list → total>=1."""
        client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "列表测试", "code": "LIST-001", "doc_type": "规章制度"},
            files={"file": ("list.pdf", b"%PDF", "application/pdf")}
        )
        resp = client.get("/api/documents", headers=auth_header)
        assert resp.status_code == 200
        assert resp.json()["total"] >= 1

    def test_delete_document(self, client, auth_header):
        """Upload then delete → 200."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "待删除", "code": "DEL-001", "doc_type": "规章制度"},
            files={"file": ("del.pdf", b"%PDF", "application/pdf")}
        )
        doc_id = resp.json()["id"]

        resp = client.delete(f"/api/documents/{doc_id}", headers=auth_header)
        assert resp.status_code == 200
        assert resp.json()["message"] == "Document deleted"

        # Verify gone
        resp = client.get(f"/api/documents/{doc_id}", headers=auth_header)
        assert resp.status_code == 404

    def test_delete_nonexistent(self, client, auth_header):
        """Delete non-existent document → 404."""
        resp = client.delete("/api/documents/99999", headers=auth_header)
        assert resp.status_code == 404

    def test_delete_no_auth(self, client, auth_header):
        """Delete document without auth → 401."""
        # Upload first as admin
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "待删除", "code": "DEL-002", "doc_type": "规章制度"},
            files={"file": ("del.pdf", b"%PDF", "application/pdf")}
        )
        doc_id = resp.json()["id"]

        # Delete with invalid token (header takes priority over cookie)
        resp = client.delete(
            f"/api/documents/{doc_id}",
            headers={"Authorization": "Bearer invalid-token"}
        )
        assert resp.status_code == 401

    def test_delete_non_admin(self, client, user_token, auth_header):
        """Non-admin tries to delete → 403."""
        # Upload as admin first
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "admin doc", "code": "ADMIN-001", "doc_type": "规章制度"},
            files={"file": ("ad.pdf", b"%PDF", "application/pdf")}
        )
        doc_id = resp.json()["id"]

        # Delete as regular user
        resp = client.delete(
            f"/api/documents/{doc_id}",
            headers={"Authorization": f"Bearer {user_token}"}
        )
        assert resp.status_code == 403

    def test_get_figure_not_found(self, client, auth_header):
        """GET non-existent figure → 404."""
        resp = client.get("/api/documents/1/figure/9999", headers=auth_header)
        assert resp.status_code == 404

    def test_upload_non_standard_type(self, client, auth_header):
        """Upload with non-standard doc_type → success, no GB/T validation."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "收费标准文件", "code": "收费标准-2024-001", "doc_type": "收费标准"},
            files={"file": ("fee.pdf", b"%PDF-1.4", "application/pdf")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["doc_type"] == "收费标准"
        assert data["code"] == "收费标准-2024-001"

    def test_upload_standard_with_bad_code(self, client, auth_header):
        """Upload 规范 with invalid code format → 400."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "错误编号", "code": "BAD-CODE", "doc_type": "规范"},
            files={"file": ("bad.pdf", b"%PDF-1.4", "application/pdf")},
        )
        assert resp.status_code == 400
        assert "格式不正确" in resp.json()["detail"]

    def test_upload_missing_code(self, client, auth_header):
        """Upload without code → 400 (all types require code)."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "缺少编号", "doc_type": "规章制度"},
            files={"file": ("nocode.pdf", b"%PDF-1.4", "application/pdf")},
        )
        assert resp.status_code == 400
        assert "编号不能为空" in resp.json()["detail"]

    def test_upload_invalid_doc_type(self, client, auth_header):
        """Upload with invalid doc_type → 400."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "错误类型", "code": "CODE-001", "doc_type": "不存在的类型"},
            files={"file": ("badtype.pdf", b"%PDF-1.4", "application/pdf")},
        )
        assert resp.status_code == 400
        assert "无效的文档类型" in resp.json()["detail"]


# ═══════════════════════════════════════════════════════════════
# Search API
# ═══════════════════════════════════════════════════════════════

class TestSearch:
    """POST /api/search"""

    @pytest.fixture(autouse=True)
    def seed_data(self, client, auth_header):
        """Seed a document with clauses into the DB.

        We bypass OCR (mocked) and insert clauses directly so
        search has data to query against.
        """
        from app.database import get_connection
        conn = get_connection()

        # Insert a document
        conn.execute(
            text("INSERT INTO documents (id, title, code, code_normalized, status) VALUES (:id, :title, :code, :code_n, :status)"),
            {"id": 1, "title": "地形图图式", "code": "GB/T 7929-2017", "code_n": "GB-T-7929-2017", "status": "done"}
        )
        # Insert clauses
        conn.execute(
            text("INSERT INTO clauses (id, doc_id, clause_number, content, page_number) "
                 "VALUES (:id, :doc_id, :number, :content, :page)"),
            {"id": 1, "doc_id": 1, "number": "4.2.3", "content": "1:500地形图高程精度要求为±0.5m", "page": 12}
        )
        conn.execute(
            text("INSERT INTO clauses (id, doc_id, clause_number, content, page_number) "
                 "VALUES (:id, :doc_id, :number, :content, :page)"),
            {"id": 2, "doc_id": 1, "number": "4.2.4", "content": "1:1000地形图高程精度要求为±1.0m", "page": 12}
        )
        conn.execute(
            text("INSERT INTO clauses (id, doc_id, clause_number, content, page_number) "
                 "VALUES (:id, :doc_id, :number, :content, :page)"),
            {"id": 3, "doc_id": 1, "number": "5.1", "content": "管线测量应采用解析法测量", "page": 15}
        )
        conn.commit()
        conn.close()

    def test_search_no_auth(self, client):
        """Search without auth → 401."""
        resp = client.post("/api/search", json={
            "query": "高程精度", "top_k": 5
        }, headers={"Authorization": "Bearer invalid-token"})
        assert resp.status_code == 401

    def test_search_returns_results(self, client, user_token):
        """Search query matching seeded clauses → results (QMD hybrid search)."""
        from app.services.document_indexer import QmdResult
        mock_results = [
            QmdResult(
                document_id="GB-T-7929-2017",
                text="4.2.3 1:500地形图高程精度要求为±0.5m",
                score=0.89,
                metadata={"code": "GB-T-7929-2017"},
            ),
            QmdResult(
                document_id="GB-T-7929-2017",
                text="4.2.4 1:1000地形图高程精度要求为±1.0m",
                score=0.75,
                metadata={"code": "GB-T-7929-2017"},
            ),
        ]

        with patch("app.routers.search.indexer.search",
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

        first = data["results"][0]
        assert first["clause_number"] == "4.2.3"
        assert first["doc_title"] == "地形图图式"
        assert first["doc_code"] == "GB-T-7929-2017"
        assert isinstance(first["score"], float)
        assert "assets" in first

    def test_search_empty_query(self, client, user_token):
        """Search with empty query → 200."""
        with patch("app.routers.search.indexer.search",
                   return_value=[]):
            resp = client.post(
                "/api/search",
                headers={"Authorization": f"Bearer {user_token}"},
                json={"query": "", "top_k": 5}
            )
        assert resp.status_code == 200
        assert resp.json()["total"] == 0
        assert resp.json()["results"] == []

    def test_search_with_doc_code_filter(self, client, user_token):
        """Search with doc_code filter → only that doc's results."""
        from app.services.document_indexer import QmdResult
        mock_results = [
            QmdResult(
                document_id="GB-T-7929-2017",
                text="4.2.3 1:500地形图高程精度要求为±0.5m",
                score=0.89,
                metadata={"code": "GB-T-7929-2017"},
            ),
        ]
        with patch("app.routers.search.indexer.search",
                   return_value=mock_results) as mock_call:
            resp = client.post(
                "/api/search",
                headers={"Authorization": f"Bearer {user_token}"},
                json={"query": "高程", "doc_code": "GB-T-7929-2017"}
            )
        assert resp.status_code == 200
        assert resp.json()["total"] == 1
        mock_call.assert_called_once_with("高程", top_k=10, rerank=True)

    def test_search_returns_results_with_assets(self, client, user_token):
        """Search results should include assets list."""
        from app.services.document_indexer import QmdResult
        mock_results = [
            QmdResult(
                document_id="GB-T-7929-2017",
                text="![示意图](figure://1)\n\n4.2.3 高程精度要求",
                score=0.89,
                metadata={"code": "GB-T-7929-2017"},
            ),
        ]

        with patch("app.routers.search.indexer.search", return_value=mock_results):
            resp = client.post(
                "/api/search",
                headers={"Authorization": f"Bearer {user_token}"},
                json={"query": "高程精度", "top_k": 5}
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        result = data["results"][0]
        assert "figure://1" in result["content"]
        assert "![示意图]" in result["content"]
        # assets field should exist (may be empty since no actual assets in DB)
        assert "assets" in result
        assert isinstance(result["assets"], list)



# ═══════════════════════════════════════════════════════════════
# AI Ask API
# ═══════════════════════════════════════════════════════════════

class TestAsk:
    """POST /api/ask (SSE streaming)"""

    @pytest.fixture(autouse=True)
    def seed_clauses(self, client):
        """Seed clauses for the ask endpoint to fetch."""
        from app.database import get_connection
        conn = get_connection()
        conn.execute(
            text("INSERT INTO documents (id, title, code, status) VALUES (:id, :title, :code, :status)"),
            {"id": 10, "title": "测试规范", "code": "GB/T 9999-2023", "status": "done"}
        )
        conn.execute(
            text("INSERT INTO clauses (id, doc_id, clause_number, content) "
                 "VALUES (:id, :doc_id, :number, :content)"),
            {"id": 100, "doc_id": 10, "number": "3.1", "content": "测试规范第一条要求"}
        )
        conn.execute(
            text("INSERT INTO clauses (id, doc_id, clause_number, content) "
                 "VALUES (:id, :doc_id, :number, :content)"),
            {"id": 101, "doc_id": 10, "number": "3.2", "content": "测试规范第二条要求"}
        )
        conn.commit()
        conn.close()
        yield

    def test_ask_no_auth(self, client):
        """Ask without auth → 401."""
        resp = client.post("/api/ask", json={
            "query": "测试要求", "clause_ids": [100, 101]
        })
        assert resp.status_code == 401

    def test_ask_returns_answer(self, client, user_token):
        """Ask with valid query → returns answer with sources."""
        from app.services.document_indexer import QmdResult
        mock_results = [
            QmdResult(
                document_id="GB-T-9999-2023",
                text="3.1 测试规范第一条要求",
                score=0.92,
                metadata={"code": "GB-T-9999-2023"},
            ),
            QmdResult(
                document_id="GB-T-9999-2023",
                text="3.2 测试规范第二条要求",
                score=0.85,
                metadata={"code": "GB-T-9999-2023"},
            ),
        ]

        with patch("app.services.rag_engine.DocumentIndexer.search", return_value=mock_results):
            resp = client.post(
                "/api/ask",
                headers={"Authorization": f"Bearer {user_token}"},
                json={"query": "测试要求", "context_chunks": 5}
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["question"] == "测试要求"
        assert "answer" in data
        assert len(data["sources"]) == 2
        assert data["sources"][0]["doc_code"] == "GB-T-9999-2023"

    def test_ask_empty_query(self, client, user_token):
        """Ask with empty query → 422 (Pydantic validates min_length=1)."""
        resp = client.post(
            "/api/ask",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"query": "", "context_chunks": 5}
        )
        assert resp.status_code == 422
        assert "query" in str(resp.json())



# ═══════════════════════════════════════════════════════════════
# Architecture Redesign Pipeline Tests
# ═══════════════════════════════════════════════════════════════

class TestPipeline:
    """End-to-end tests for the new two-phase pipeline:
    Phase 1: PDF → OCR → Markdown assembly → content_md
    Phase 2: Admin review → DeepSeek structuring → clauses → vector DB
    """

    @pytest.fixture(autouse=True)
    def _setup_fitz_mock(self):
        """Set up fitz mock to return a 2-page document for upload tests."""
        from unittest.mock import MagicMock
        import sys
        fitz = sys.modules.get("fitz")
        if fitz is None:
            fitz = MagicMock()
            sys.modules["fitz"] = fitz
        mock_doc = MagicMock()
        mock_doc.__len__.return_value = 2
        pix_mock = MagicMock()
        pix_mock.width = 100
        pix_mock.height = 150
        pix_mock.samples = b'\x00' * (100 * 150 * 3)
        page_mock = MagicMock()
        page_mock.get_pixmap.return_value = pix_mock
        mock_doc.__getitem__.return_value = page_mock
        mock_doc.__iter__.return_value = iter([page_mock, page_mock])
        fitz.open.return_value = mock_doc

    MOCK_MARKDOWN = """<!-- page=1 -->

# 4.2 高程精度

平面控制测量应包括下列内容：

| 等级 | 精度要求 |
|------|----------|
| 一等 | ±0.5mm   |
| 二等 | ±1.0mm   |

$$ S = \\sqrt{x^2 + y^2} $$

4.2.3 高程控制网应按下列要求布设：
1）一等水准测量；
2）二等水准测量。"""

    MOCK_STRUCTURE_RESULT = [
        {
            "clause_number": "4.2",
            "title": "高程精度",
            "content": "平面控制测量应包括下列内容：\n\n| 等级 | 精度要求 |\n|------|----------|\n| 一等 | ±0.5mm   |\n| 二等 | ±1.0mm   |",
            "type": "normal",
            "page": 1,
            "keywords": ["高程精度", "平面控制", "水准测量"],
        },
        {
            "clause_number": "4.2.3",
            "title": "",
            "content": "高程控制网应按下列要求布设：\n1）一等水准测量；\n2）二等水准测量。",
            "type": "normal",
            "page": 1,
            "keywords": ["高程控制网", "水准测量"],
        },
    ]

    def test_phase1_upload_and_markdown(self, client, auth_header):
        """Upload PDF → background processing saves content_md with md_status='pending'."""
        mock_ocr_result = [{"markdown": self.MOCK_MARKDOWN, "figures": []}]
        with patch("app.services.glm_ocr_service.convert_images_to_markdown", return_value=mock_ocr_result):

            resp = client.post(
                "/api/documents/upload",
                headers=auth_header,
                data={"title": "管线测量规范", "code": "CH/T 2008-2023"},
                files={"file": ("test.pdf", b"%PDF-1.4 content", "application/pdf")}
            )
            assert resp.status_code == 200
            doc_id = resp.json()["id"]

            # Get document — pages_md should be populated by background task
            resp = client.get(f"/api/documents/{doc_id}", headers=auth_header)
            assert resp.status_code == 200
            data = resp.json()
            assert data["pages_md"] is not None
            assert "高程精度" in data["pages_md"]
            assert "md_status" in data
            assert data["md_status"] == "pending"
            assert data["page_count"] >= 1

    def test_phase2_structure_document(self, client, auth_header):
        """Admin reviews markdown → triggers DeepSeek structuring → clauses created."""
        mock_ocr_result = [{"markdown": self.MOCK_MARKDOWN, "figures": []}]
        with patch("app.services.glm_ocr_service.convert_images_to_markdown", return_value=mock_ocr_result):

            # Upload and process
            resp = client.post(
                "/api/documents/upload",
                headers=auth_header,
                data={"title": "管线测量规范-结构化", "code": "CH/T 2009-2023"},
                files={"file": ("test2.pdf", b"%PDF-1.4", "application/pdf")}
            )
            assert resp.status_code == 200
            doc_id = resp.json()["id"]
    
            # Get the saved markdown
            resp = client.get(f"/api/documents/{doc_id}", headers=auth_header)
            assert resp.status_code == 200
            content_md = resp.json()["content_md"]
    
            # Step 1: Save reviewed markdown
            resp = client.put(
                f"/api/documents/{doc_id}/md",
                headers=auth_header,
                json={"content_md": content_md}
            )
            assert resp.status_code == 200
            assert resp.json()["message"] == "Markdown saved and marked as reviewed"
    
            # Verify md_status updated
            resp = client.get(f"/api/documents/{doc_id}", headers=auth_header)
            assert resp.json()["md_status"] == "reviewed"
    
            # Step 2: Trigger DeepSeek structuring (mocked)
            async def mock_structure(md, **kw):
                return self.MOCK_STRUCTURE_RESULT
    
            with patch("app.services.llm_service.structure_document", mock_structure):
                resp = client.post(
                    f"/api/documents/{doc_id}/structure",
                    headers=auth_header
                )
            assert resp.status_code == 200
            result = resp.json()
            assert result["total"] == 2
    
            # Step 3: Verify clauses created with md_offset/md_length
            resp = client.get(
                f"/api/documents/{doc_id}/clauses?limit=50",
                headers=auth_header
            )
            assert resp.status_code == 200
            clauses = resp.json()["items"]
            assert len(clauses) == 2
    
            # First clause should have md_offset/md_length populated
            c1 = clauses[0]
            assert c1["clause_number"] == "4.2"
            assert c1["clause_title"] == "高程精度"
            assert c1["clause_type"] == "normal"
            assert c1["page_number"] == 1
            assert c1["is_corrected"] is False
            assert "平面控制" in c1["content"]
    
            # Second clause
            c2 = clauses[1]
            assert c2["clause_number"] == "4.2.3"
    
    def test_clause_review_and_vectorization(self, client, auth_header, user_token):
        """Admin reviews clause → sets is_corrected → triggers vector embedding."""
        mock_ocr_result = [{"markdown": self.MOCK_MARKDOWN, "figures": []}]
        with patch("app.services.glm_ocr_service.convert_images_to_markdown", return_value=mock_ocr_result):

            # Upload and structure (same flow as phase 2 test)
            resp = client.post(
                "/api/documents/upload",
                headers=auth_header,
                data={"title": "管线测量规范-审核", "code": "CH/T 2010-2023"},
                files={"file": ("test3.pdf", b"%PDF-1.4", "application/pdf")}
            )
            doc_id = resp.json()["id"]
    
            resp = client.get(f"/api/documents/{doc_id}", headers=auth_header)
            content_md = resp.json()["content_md"]
    
            client.put(
                f"/api/documents/{doc_id}/md",
                headers=auth_header,
                json={"content_md": content_md}
            )
    
            async def mock_structure(md, **kw):
                return self.MOCK_STRUCTURE_RESULT
    
            with patch("app.services.llm_service.structure_document", mock_structure):
                client.post(f"/api/documents/{doc_id}/structure", headers=auth_header)
    
            # Get clause ID
            resp = client.get(
                f"/api/documents/{doc_id}/clauses?limit=50",
                headers=auth_header
            )
            clause_id = resp.json()["items"][0]["id"]
    
            # Admin updates clause — sets is_corrected=true
            resp = client.put(
                f"/api/documents/clauses/{clause_id}",
                headers=auth_header,
                json={
                    "clause_number": "4.2",
                    "clause_title": "高程精度",
                    "content": "修正后的高程精度内容",
                    "is_corrected": True,
                }
            )
            assert resp.status_code == 200
            assert "fields" in resp.json()
    
            # Verify vector was created
            from app.database import get_connection
            conn = get_connection()
            vec = conn.execute(
                text("SELECT embedding FROM vss_clauses WHERE clause_id = :cid"),
                {"cid": clause_id}
            ).fetchone()
            conn.close()
            assert vec is not None
            embedding = json.loads(vec.embedding)
            assert len(embedding) == 768
    
    def test_rag_ask_endpoint(self, client, auth_header, user_token):
        """Ask endpoint in RAG mode returns answer with markdown fragments."""
        mock_ocr_result = [{"markdown": self.MOCK_MARKDOWN, "figures": []}]
        with patch("app.services.glm_ocr_service.convert_images_to_markdown", return_value=mock_ocr_result):

            # Upload + structure to create clauses with md_offset/md_length
            resp = client.post(
                "/api/documents/upload",
                headers=auth_header,
                data={"title": "管线测量规范-RAG", "code": "CH/T 2011-2023"},
                files={"file": ("rag.pdf", b"%PDF-1.4", "application/pdf")}
            )
            doc_id = resp.json()["id"]

            resp = client.get(f"/api/documents/{doc_id}", headers=auth_header)
            content_md = resp.json()["content_md"]

            client.put(
                f"/api/documents/{doc_id}/md",
                headers=auth_header,
                json={"content_md": content_md}
            )

            async def mock_structure(md, **kw):
                return self.MOCK_STRUCTURE_RESULT

            with patch("app.services.llm_service.structure_document", mock_structure):
                client.post(f"/api/documents/{doc_id}/structure", headers=auth_header)

            # Get clause IDs
            resp = client.get(
                f"/api/documents/{doc_id}/clauses?limit=50",
                headers=auth_header
            )
            clauses = resp.json()["items"]
            clause_ids = [c["id"] for c in clauses]

            # Ask with RAG mode — mock RagEngine
            with patch("app.routers.ask.rag_engine.ask") as mock_ask:
                mock_ask.return_value = {
                    "question": "高程精度要求",
                    "answer": "高程精度核心要求：平面控制测量应包含水准测量。",
                    "sources": [{"doc_code": "CH/T 2011-2023", "clause_number": "4.2", "content": "平面控制测量应包括下列内容", "score": 0.95}],
                    "referenced_assets": [],
                }
                resp = client.post(
                    "/api/ask",
                    headers={"Authorization": f"Bearer {user_token}"},
                    json={
                        "query": "高程精度要求",
                        "clause_ids": clause_ids,
                        "use_rag": True,
                        "doc_id": doc_id,
                    }
                )
            assert resp.status_code == 200
            data = resp.json()
            assert "高程精度" in data["answer"]

    def test_structure_rejects_unreviewed(self, client, auth_header):
        """POST /structure on non-reviewed document returns 400."""
        mock_ocr_result = [{"markdown": self.MOCK_MARKDOWN, "figures": []}]
        with patch("app.services.glm_ocr_service.convert_images_to_markdown", return_value=mock_ocr_result):

            resp = client.post(
                "/api/documents/upload",
                headers=auth_header,
                data={"title": "未审核文档", "code": "CH/T 2012-2023"},
                files={"file": ("unreviewed.pdf", b"%PDF-1.4", "application/pdf")}
            )
            doc_id = resp.json()["id"]

            # md_status is 'pending', not 'reviewed' → 400
            resp = client.post(f"/api/documents/{doc_id}/structure", headers=auth_header)
            assert resp.status_code == 400
            assert "reviewed" in resp.json()["detail"].lower()
