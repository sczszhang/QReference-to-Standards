import pytest
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


class TestSyncChapters:
    def test_sync_chapters_success(self, monkeypatch):
        # Mock session
        mock_session = {
            "session_id": "test-123",
            "chapters": [],
            "updated_at": "2024-01-01T00:00:00",
        }
        from app.routers import bid
        original_get = bid.session_manager.get_session
        original_update = bid.session_manager.update_session

        bid.session_manager.get_session = lambda sid: mock_session if sid == "test-123" else None

        def mock_update(sid, updates):
            mock_session.update(updates)
            return mock_session
        bid.session_manager.update_session = mock_update

        try:
            resp = client.post("/api/bid/test-123/sync-chapters", json={
                "chapters": [{"title": "章1", "content": "新内容"}]
            })
            assert resp.status_code == 200
            assert resp.json()["detail"] == "已同步"
            assert mock_session["chapters"][0]["content"] == "新内容"
        finally:
            bid.session_manager.get_session = original_get
            bid.session_manager.update_session = original_update

    def test_sync_chapters_session_not_found(self):
        resp = client.post("/api/bid/nonexist/sync-chapters", json={"chapters": []})
        assert resp.status_code == 404


class TestBidUploadLimits:
    def test_single_file_too_large(self):
        import io
        large_file = ("tender.pdf", io.BytesIO(b"x" * (51 * 1024 * 1024)), "application/pdf")
        resp = client.post(
            "/api/bid/analyze",
            files={"files": large_file}
        )
        assert resp.status_code == 413

    def test_file_type_rejected(self):
        import io
        bad_file = ("tender.exe", io.BytesIO(b"exe content"), "application/x-msdownload")
        resp = client.post(
            "/api/bid/analyze",
            files={"files": bad_file}
        )
        assert resp.status_code == 400
