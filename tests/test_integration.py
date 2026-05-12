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
                "description": "A test standard"
            },
            files={"file": ("test.pdf", pdf_content, "application/pdf")}
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["title"] == "测试规范"
        assert data["code"] == "GB/T 12345-2023"
        assert data["status"] == "pending"
        assert data["id"] > 0

    def test_upload_non_pdf_rejected(self, client, auth_header):
        """Upload a non-PDF file → 400."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "bad file"},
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
            data={"title": "单文档查询测试", "code": "GB/T 9999-2023"},
            files={"file": ("doc.pdf", b"%PDF-1.4 content", "application/pdf")}
        )
        doc_id = resp.json()["id"]

        # GET by id
        resp = client.get(f"/api/documents/{doc_id}", headers=auth_header)
        assert resp.status_code == 200
        data = resp.json()
        assert data["title"] == "单文档查询测试"
        assert data["code"] == "GB/T 9999-2023"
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
            data={"title": "状态测试"},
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
        """Upload a document, then list → total=1."""
        client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "列表测试"},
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
            data={"title": "待删除"},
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
            data={"title": "待删除"},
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
            data={"title": "admin doc"},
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
            text("INSERT INTO documents (id, title, code, status) VALUES (:id, :title, :code, :status)"),
            {"id": 1, "title": "地形图图式", "code": "GB/T 7929-2017", "status": "done"}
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
        """Search query matching seeded clauses → results (fallback to vector search)."""
        from app.models import SearchResult
        mock_results = [
            SearchResult(
                clause_id=1, clause_number="4.2.3",
                content="1:500地形图高程精度要求为±0.5m",
                page_number=12, document_title="地形图图式",
                document_code="GB/T 7929-2017", score=0.89
            ),
            SearchResult(
                clause_id=2, clause_number="4.2.4",
                content="1:1000地形图高程精度要求为±1.0m",
                page_number=12, document_title="地形图图式",
                document_code="GB/T 7929-2017", score=0.75
            ),
        ]

        with patch("app.services.typesense_service.search",
                   return_value=None):  # Typesense unavailable → fallback
            with patch("app.routers.search.search_similar",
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
        assert first["document"]["title"] == "地形图图式"
        assert first["document"]["code"] == "GB/T 7929-2017"
        assert first["page_number"] == 12
        assert isinstance(first["score"], float)
        # Fallback path has no highlight data
        assert first.get("highlight") is None

    def test_search_empty_query(self, client, user_token):
        """Search with empty query → 200."""
        from app.models import SearchResult
        with patch("app.services.typesense_service.search",
                   return_value=None):
            with patch("app.routers.search.search_similar",
                       return_value=[]):
                resp = client.post(
                    "/api/search",
                    headers={"Authorization": f"Bearer {user_token}"},
                    json={"query": "", "top_k": 5}
                )
        assert resp.status_code == 200
        assert resp.json()["total"] == 0
        assert resp.json()["results"] == []

    def test_search_with_doc_id_filter(self, client, user_token):
        """Search with doc_id filter → only that doc's results."""
        from app.models import SearchResult
        mock_results = [
            SearchResult(
                clause_id=1, clause_number="4.2.3",
                content="1:500地形图高程精度要求为±0.5m",
                page_number=12, document_title="地形图图式",
                document_code="GB/T 7929-2017", score=0.89
            ),
        ]
        with patch("app.services.typesense_service.search",
                   return_value=None):
            with patch("app.routers.search.search_similar",
                       return_value=mock_results) as mock_call:
                resp = client.post(
                    "/api/search",
                    headers={"Authorization": f"Bearer {user_token}"},
                    json={"query": "高程", "doc_id": 1}
                )
        assert resp.status_code == 200
        assert resp.json()["total"] == 1
        mock_call.assert_called_once_with("高程", top_k=10, doc_id=1)

    def test_search_returns_markdown_with_figures(self, client, user_token):
        """Search results should include figures list."""
        from app.models import SearchResult
        mock_results = [
            SearchResult(
                clause_id=1, clause_number="4.2.3",
                content="![示意图](figure://1)\n\n4.2.3 高程精度要求",
                page_number=12, doc_id=1,
                document_title="地形图图式",
                document_code="GB/T 7929-2017", score=0.89
            ),
        ]

        with patch("app.services.typesense_service.search",
                   return_value=None):
            with patch("app.routers.search.search_similar", return_value=mock_results):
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
        # figures field should exist (may be empty since no actual figures in DB)
        assert "figures" in result
        assert isinstance(result["figures"], list)

    def test_search_returns_highlight_with_typesense(self, client, user_token):
        """When Typesense is available, results include highlight info."""
        from unittest.mock import MagicMock
        mock_ts_response = {
            "hits": [
                {
                    "document": {
                        "id": "1", "clause_number": "4.2.3",
                        "content": "1:500地形图高程精度要求为±0.5m",
                        "standard_code": "GB/T 7929-2017",
                        "standard_title": "地形图图式",
                        "doc_id": 1, "page_number": 12,
                    },
                    "text_match_info": {"score": 890000},
                    "highlights": [
                        {"field": "content", "snippet": "高程精度要求为<b>±0.5m</b>",
                         "indices": [0]},
                    ],
                }
            ],
            "found": 1,
        }

        with patch("app.services.typesense_service.get_client") as mock_get:
            mock_client = MagicMock()
            mock_client.collections.__getitem__.return_value.documents.search.return_value = mock_ts_response
            mock_get.return_value = mock_client

            resp = client.post(
                "/api/search",
                headers={"Authorization": f"Bearer {user_token}"},
                json={"query": "高程精度", "top_k": 5}
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        hl = data["results"][0].get("highlight")
        assert hl is not None
        assert "±0.5m" in hl["snippet"]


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

    def test_ask_returns_sse_stream(self, client, user_token):
        """Ask with valid clause IDs → SSE stream."""
        # Mock DeepSeek API response
        async def mock_stream_summary(query, clause_texts):
            yield "data: " + json.dumps({
                "choices": [{"delta": {"content": "第一条核心要求是必须遵守测试规范3.1。"}}]
            }) + "\n\n"
            yield "data: " + json.dumps({
                "choices": [{"delta": {"content": "第二条要求参见3.2。"}}]
            }) + "\n\n"
            yield "data: [DONE]\n\n"

        with patch("app.routers.ask.stream_summary", mock_stream_summary):
            resp = client.post(
                "/api/ask",
                headers={"Authorization": f"Bearer {user_token}"},
                json={"query": "测试要求", "clause_ids": [100, 101]}
            )
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        assert resp.headers["cache-control"] == "no-cache"

    def test_ask_empty_clause_ids(self, client, user_token):
        """Ask with empty clause_ids → 422 (Pydantic validates min_length=1)."""
        resp = client.post(
            "/api/ask",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"query": "nothing", "clause_ids": []}
        )
        assert resp.status_code == 422
        assert "clause_ids" in str(resp.json())


# ═══════════════════════════════════════════════════════════════
# Layout Analysis (PP-Structure)
# ═══════════════════════════════════════════════════════════════

class TestLayoutAnalysis:
    """Test PP-Structure layout analysis and figure detection."""

    def test_analyze_layout_returns_regions(self):
        """Mock PP-Structure and verify layout analysis returns typed regions."""
        from app.services.ocr_service import analyze_layout
        import numpy as np
        from unittest.mock import patch, MagicMock
        mock_results = [
            {"type": "text", "bbox": [0, 0, 100, 30], "res": {"text": "测试段落"}},
            {"type": "figure", "bbox": [0, 50, 200, 200], "res": {"text": ""}, "img": np.zeros((150, 200, 3), dtype=np.uint8)},
        ]
        mock_engine = patch("app.services.ocr_service.get_layout_engine",
                            return_value=MagicMock(return_value=mock_results))
        mock_engine.start()
        try:
            from PIL import Image
            img = Image.new("RGB", (400, 300))
            regions = analyze_layout(img)
            assert len(regions) == 2
            assert regions[0]["type"] == "text"
            assert regions[1]["type"] == "figure"
        finally:
            mock_engine.stop()

    def test_crop_figure(self):
        """Verify crop_figure correctly extracts a sub-region."""
        from app.services.ocr_service import crop_figure
        from PIL import Image
        img = Image.new("RGB", (400, 300), color="red")
        cropped = crop_figure(img, [50, 50, 150, 150])
        assert cropped.size == (100, 100)

    def test_extract_caption(self):
        """Verify caption extraction finds nearby figure labels."""
        from app.services.ocr_service import extract_caption
        regions = [
            {"type": "text", "bbox": [0, 0, 100, 20], "content": "图 1 高程控制网"},
        ]
        caption = extract_caption("figure", regions, [0, 30, 200, 150])
        assert "图 1" in caption

    def test_extract_caption_no_match(self):
        """Verify caption extraction returns empty string when no caption is found."""
        from app.services.ocr_service import extract_caption
        regions = [
            {"type": "text", "bbox": [0, 0, 100, 20], "content": "普通段落文字"},
        ]
        caption = extract_caption("figure", regions, [0, 30, 200, 150])
        assert caption == ""

    def test_extract_caption_english(self):
        """Verify caption extraction handles English figure labels."""
        from app.services.ocr_service import extract_caption
        regions = [
            {"type": "text", "bbox": [0, 0, 100, 20], "content": "Figure 2 Control Network"},
        ]
        caption = extract_caption("figure", regions, [0, 30, 200, 150])
        assert "Figure 2" in caption

    def test_extract_caption_table(self):
        """Verify caption extraction handles table labels."""
        from app.services.ocr_service import extract_caption
        regions = [
            {"type": "text", "bbox": [0, 200, 100, 220], "content": "表 4.2 高程测量成果"},
        ]
        caption = extract_caption("table", regions, [0, 150, 200, 190])
        assert "表 4.2" in caption

    def test_crop_figure_dimensions(self):
        """Verify crop_figure produces correct dimensions."""
        from app.services.ocr_service import crop_figure
        from PIL import Image
        img = Image.new("RGB", (800, 600), color="blue")
        cropped = crop_figure(img, [100, 100, 500, 400])
        assert cropped.size == (400, 300)


# ═══════════════════════════════════════════════════════════════
# Markdown Assembly Tests (no external deps, no mocking needed)
# ═══════════════════════════════════════════════════════════════

class TestMarkdownAssembly:
    def test_interleave_figures_empty(self):
        from app.services.text_processor import interleave_figures
        result = interleave_figures(["段落1", "段落2"], [], {})
        assert result == ["段落1", "段落2"]

    def test_interleave_figures_inserts_reference(self):
        from app.services.text_processor import interleave_figures
        paragraphs = ["第一条 总则", "本规范适用于测绘"]
        figs = [
            {"bbox": [0, 50, 100, 150], "type": "figure", "caption": "示意图"},
        ]
        ids = {0: 1}
        result = interleave_figures(paragraphs, figs, ids)
        assert any("\n![示意图](figure://1)\n" in p for p in result)

    def test_assemble_markdown_list(self):
        from app.services.text_processor import assemble_markdown
        result = assemble_markdown(["第一段", "第二段"])
        assert result == "第一段\n\n第二段"

    def test_assemble_markdown_string_passthrough(self):
        from app.services.text_processor import assemble_markdown
        result = assemble_markdown("已有文本")
        assert result == "已有文本"

    def test_process_page_blocks_markdown_fallback(self):
        from app.services.text_processor import process_page_blocks_markdown
        # With empty figures, should behave like plain text processing
        blocks = [{"text": "第一条 总则", "bbox": [[0,0],[50,0],[50,20],[0,20]], "confidence": 0.95}]
        result = process_page_blocks_markdown(blocks, [], {}, 5)
        assert len(result) == 1
        assert result[0]["page_number"] == 5
        assert result[0]["content"] == "第一条 总则"

    def test_process_page_blocks_markdown_with_figures(self):
        from app.services.text_processor import process_page_blocks_markdown
        # Paragraph blocks: first clause at top, second clause below
        blocks = [
            {"text": "第一条 总则", "bbox": [[0,0],[200,0],[200,30],[0,30]], "confidence": 0.95},
            {"text": "本规范适用于测绘", "bbox": [[0,40],[300,40],[300,70],[0,70]], "confidence": 0.95},
            {"text": "第二条 精度要求", "bbox": [[0,200],[200,200],[200,230],[0,230]], "confidence": 0.95},
            {"text": "精度指标如下", "bbox": [[0,240],[200,240],[200,270],[0,270]], "confidence": 0.95},
        ]
        # Figure between clause groups at y~140 (between y=70 and y=200)
        figs = [
            {"bbox": [0, 100, 300, 180], "type": "figure", "caption": "示意图"},
        ]
        ids = {0: 42}
        result = process_page_blocks_markdown(blocks, figs, ids, 3)
        assert len(result) == 2
        # Figure reference should appear in first clause (before second clause)
        assert "figure://42" in result[0]["content"]
        assert "第一条" in result[0]["content"]
        assert "第二条" in result[1]["content"]


# ═══════════════════════════════════════════════════════════════
# Text Processor Unit Tests (no external deps, no mocking needed)
# ═══════════════════════════════════════════════════════════════

class TestTextProcessor:
    """Unit tests for text_processor.py — pure logic, no API needed."""

    def make_block(self, text, x1=0, y1=0, x2=100, y2=30):
        return {
            "text": text,
            "bbox": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]],
            "confidence": 0.95
        }

    def test_sort_blocks_top_to_bottom(self):
        from app.services.text_processor import sort_blocks
        top = self.make_block("上", y1=0, y2=30)
        bottom = self.make_block("下", y1=100, y2=130)
        result = sort_blocks([bottom, top])
        assert result[0]["text"] == "上"
        assert result[1]["text"] == "下"

    def test_sort_blocks_left_to_right(self):
        from app.services.text_processor import sort_blocks
        left = self.make_block("左", x1=0, x2=50)
        right = self.make_block("右", x1=100, x2=150)
        result = sort_blocks([right, left])
        assert result[0]["text"] == "左"
        assert result[1]["text"] == "右"

    def test_merge_paragraphs_same_row(self):
        from app.services.text_processor import merge_paragraphs
        blocks = [
            self.make_block("测试", x1=0, x2=50),
            self.make_block("规范", x1=55, x2=100),
        ]
        result = merge_paragraphs(blocks)
        assert len(result) == 1
        assert "测试" in result[0]
        assert "规范" in result[0]

    def test_merge_paragraphs_different_rows(self):
        from app.services.text_processor import merge_paragraphs
        blocks = [
            self.make_block("第一行", y1=0, y2=30),
            self.make_block("第二行", y1=100, y2=130),
        ]
        result = merge_paragraphs(blocks)
        assert len(result) == 2

    def test_merge_paragraphs_empty(self):
        from app.services.text_processor import merge_paragraphs
        assert merge_paragraphs([]) == []

    def test_is_clause_start_chinese(self):
        from app.services.text_processor import is_clause_start
        assert is_clause_start("第一条 总则") is True
        assert is_clause_start("第十二条 测量") is True
        assert is_clause_start("这是普通段落") is False

    def test_is_clause_start_numeric(self):
        from app.services.text_processor import is_clause_start
        assert is_clause_start("4.2.3 高程精度") is True
        assert is_clause_start("4.2 精度要求") is True
        assert is_clause_start("A.1 附录") is True

    def test_split_clauses(self):
        from app.services.text_processor import split_clauses
        paragraphs = [
            "前言段落",
            "第一条 总则",
            "本规范适用于所有测绘项目",
            "第二条 引用标准",
            "引用GB/T 12345标准"
        ]
        clauses = split_clauses(paragraphs)
        assert len(clauses) == 3
        assert clauses[0]["number"] == ""
        assert clauses[0]["content"] == "前言段落"
        assert clauses[1]["number"] == "第一条"
        assert "总则" in clauses[1]["content"]
        assert clauses[2]["number"] == "第二条"

    def test_process_page_blocks_full_pipeline(self):
        from app.services.text_processor import process_page_blocks
        blocks = [
            self.make_block("第一条 总则"),
            self.make_block("本规范适用于所有测绘项目"),
        ]
        clauses = process_page_blocks(blocks, page_number=5)
        assert len(clauses) == 1
        assert clauses[0]["page_number"] == 5
