"""Tests for review.py collaborative review API."""

import pytest
from sqlalchemy import text
from unittest.mock import patch, MagicMock
import sys

from app.database import get_connection


def _seed_doc_with_clauses(client, auth_header):
    """Upload a doc, save md, structure it, return (doc_id, clause_ids, admin_token)."""
    sys.modules["fitz"] = MagicMock()

    mock_ocr = [{"markdown": "# Test\n\n## 4.1 A\n\nContent A\n\n## 4.2 B\n\nContent B", "figures": []}]
    with patch("app.services.glm_ocr_service.convert_images_to_markdown", return_value=mock_ocr):
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "Review Test", "code": "CH/T 2024-2024"},
            files={"file": ("rev.pdf", b"%PDF-1.4", "application/pdf")}
        )
        assert resp.status_code == 200
        doc_id = resp.json()["id"]

    # Save md and trigger structure
    resp = client.get(f"/api/documents/{doc_id}", headers=auth_header)
    client.put(f"/api/documents/{doc_id}/md", headers=auth_header,
               json={"content_md": resp.json()["content_md"]})

    async def mock_structure(md, **kw):
        return [
            {"clause_number": "4.1", "chapter_title": "A", "content": "Content A", "page_number": 1},
            {"clause_number": "4.2", "chapter_title": "B", "content": "Content B", "page_number": 1},
        ]

    with patch("app.services.llm_service.structure_document", mock_structure):
        client.post(f"/api/documents/{doc_id}/structure", headers=auth_header)

    resp = client.get(f"/api/documents/{doc_id}/clauses?limit=50", headers=auth_header)
    clause_ids = [c["id"] for c in resp.json()["items"]]
    return doc_id, clause_ids


class TestReviewFlow:
    def test_assign_reviewers(self, client, auth_header, user_token):
        """Admin assigns clauses to a reviewer."""
        doc_id, clause_ids = _seed_doc_with_clauses(client, auth_header)

        # Get testuser id
        conn = get_connection()
        try:
            row = conn.execute(text("SELECT id FROM users WHERE username = 'testuser'")).fetchone()
            reviewer_id = row.id
        finally:
            conn.close()

        resp = client.post(
            f"/api/documents/{doc_id}/assign",
            headers=auth_header,
            json={"reviewer_ids": [reviewer_id], "strategy": "chapter_split"}
        )
        assert resp.status_code == 200
        assert resp.json()["assigned"] == len(clause_ids)

    def test_lock_and_update_clause(self, client, auth_header, user_token):
        """Reviewer locks a clause and updates content."""
        doc_id, clause_ids = _seed_doc_with_clauses(client, auth_header)
        clause_id = clause_ids[0]

        # Assign to testuser
        conn = get_connection()
        try:
            row = conn.execute(text("SELECT id FROM users WHERE username = 'testuser'")).fetchone()
            reviewer_id = row.id
        finally:
            conn.close()

        client.post(f"/api/documents/{doc_id}/assign", headers=auth_header,
                    json={"reviewer_ids": [reviewer_id], "strategy": "chapter_split"})

        # Lock as testuser
        resp = client.post(f"/api/clauses/{clause_id}/lock",
                           headers={"Authorization": f"Bearer {user_token}"})
        assert resp.status_code == 200
        assert resp.json()["success"] is True

        # Heartbeat
        resp = client.post(f"/api/clauses/{clause_id}/heartbeat",
                           headers={"Authorization": f"Bearer {user_token}"})
        assert resp.status_code == 200

        # Update content
        resp = client.put(f"/api/clauses/{clause_id}/content",
                          headers={"Authorization": f"Bearer {user_token}"},
                          json={"content": "Updated content", "version": 1})
        assert resp.status_code == 200
        assert resp.json()["version"] == 2

    def test_version_conflict(self, client, auth_header, user_token):
        """Optimistic lock rejects stale version."""
        doc_id, clause_ids = _seed_doc_with_clauses(client, auth_header)
        clause_id = clause_ids[0]

        conn = get_connection()
        try:
            row = conn.execute(text("SELECT id FROM users WHERE username = 'testuser'")).fetchone()
            reviewer_id = row.id
        finally:
            conn.close()

        client.post(f"/api/documents/{doc_id}/assign", headers=auth_header,
                    json={"reviewer_ids": [reviewer_id], "strategy": "chapter_split"})

        client.post(f"/api/clauses/{clause_id}/lock",
                    headers={"Authorization": f"Bearer {user_token}"})

        # Stale version
        resp = client.put(f"/api/clauses/{clause_id}/content",
                          headers={"Authorization": f"Bearer {user_token}"},
                          json={"content": "X", "version": 99})
        assert resp.status_code == 409

    def test_submit_review_and_finalize(self, client, auth_header, user_token):
        """Reviewer submits passed, admin finalizes."""
        doc_id, clause_ids = _seed_doc_with_clauses(client, auth_header)

        conn = get_connection()
        try:
            row = conn.execute(text("SELECT id FROM users WHERE username = 'testuser'")).fetchone()
            reviewer_id = row.id
        finally:
            conn.close()

        client.post(f"/api/documents/{doc_id}/assign", headers=auth_header,
                    json={"reviewer_ids": [reviewer_id], "strategy": "chapter_split"})

        for cid in clause_ids:
            client.post(f"/api/clauses/{cid}/lock",
                        headers={"Authorization": f"Bearer {user_token}"})
            resp = client.post(f"/api/clauses/{cid}/review",
                               headers={"Authorization": f"Bearer {user_token}"},
                               json={"status": "passed", "note": "OK"})
            assert resp.status_code == 200

        # Finalize as admin
        resp = client.post(f"/api/documents/{doc_id}/finalize", headers=auth_header)
        assert resp.status_code == 200
        assert resp.json()["status"] == "indexed"

    def test_finalize_with_pending_rejected(self, client, auth_header, user_token):
        """Admin cannot finalize if clauses still pending."""
        doc_id, clause_ids = _seed_doc_with_clauses(client, auth_header)

        conn = get_connection()
        try:
            row = conn.execute(text("SELECT id FROM users WHERE username = 'testuser'")).fetchone()
            reviewer_id = row.id
        finally:
            conn.close()

        client.post(f"/api/documents/{doc_id}/assign", headers=auth_header,
                    json={"reviewer_ids": [reviewer_id], "strategy": "chapter_split"})

        # Only review one clause
        client.post(f"/api/clauses/{clause_ids[0]}/lock",
                    headers={"Authorization": f"Bearer {user_token}"})
        client.post(f"/api/clauses/{clause_ids[0]}/review",
                    headers={"Authorization": f"Bearer {user_token}"},
                    json={"status": "passed"})

        resp = client.post(f"/api/documents/{doc_id}/finalize", headers=auth_header)
        assert resp.status_code == 400

    def test_review_board(self, client, auth_header, user_token):
        """Reviewer sees assigned clauses on review board."""
        doc_id, clause_ids = _seed_doc_with_clauses(client, auth_header)

        conn = get_connection()
        try:
            row = conn.execute(text("SELECT id FROM users WHERE username = 'testuser'")).fetchone()
            reviewer_id = row.id
        finally:
            conn.close()

        client.post(f"/api/documents/{doc_id}/assign", headers=auth_header,
                    json={"reviewer_ids": [reviewer_id], "strategy": "chapter_split"})

        resp = client.get(f"/api/documents/{doc_id}/review-board",
                          headers={"Authorization": f"Bearer {user_token}"})
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["my_clauses"]) == len(clause_ids)
        assert data["pending_count"] == len(clause_ids)

    def test_add_comment(self, client, auth_header, user_token):
        """Reviewer adds a comment."""
        doc_id, clause_ids = _seed_doc_with_clauses(client, auth_header)
        clause_id = clause_ids[0]

        resp = client.post(f"/api/clauses/{clause_id}/comment",
                           headers={"Authorization": f"Bearer {user_token}"},
                           json={"type": "inline", "target_text": "Content",
                                 "suggestion": "Change to Text"})
        assert resp.status_code == 200

    def test_non_admin_cannot_assign(self, client, user_token):
        """Regular user cannot assign reviewers."""
        resp = client.post("/api/documents/1/assign",
                           headers={"Authorization": f"Bearer {user_token}"},
                           json={"reviewer_ids": [1]})
        assert resp.status_code == 403

    def test_non_admin_cannot_finalize(self, client, user_token):
        """Regular user cannot finalize document."""
        resp = client.post("/api/documents/1/finalize",
                           headers={"Authorization": f"Bearer {user_token}"})
        assert resp.status_code == 403
