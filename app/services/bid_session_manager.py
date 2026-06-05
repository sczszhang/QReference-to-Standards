import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from app import config
from app.services.base_session_manager import BaseSessionManager

logger = logging.getLogger(__name__)

SESSIONS_DIR = config.DATA_DIR / "writing_sessions" / "bid"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)


class BidSessionManager(BaseSessionManager):
    """Manages bid writing sessions as JSON files."""

    SESSIONS_DIR = SESSIONS_DIR

    def create_session(self, project_name: str = "",
                       tender_text: str = "",
                       reference_text: str = "",
                       analysis: Optional[dict] = None,
                       outline: Optional[List[str]] = None) -> dict:
        session_id = str(uuid.uuid4())
        now = datetime.now().isoformat()
        session = {
            "session_id": session_id,
            "project_name": project_name,
            "tender_text": tender_text,
            "reference_text": reference_text,
            "analysis": analysis or {},
            "outline": outline or [],
            "chapters": [],
            "status": "analysis",
            "created_at": now,
            "updated_at": now,
        }
        self._save(session_id, session)
        return session

    def add_chapter(self, session_id: str, chapter_title: str, content: str) -> Optional[dict]:
        session = self.get_session(session_id)
        if not session:
            return None
        session.setdefault("chapters", []).append({
            "title": chapter_title,
            "content": content,
        })
        session["updated_at"] = datetime.now().isoformat()
        self._save(session_id, session)
        return session

    def update_analysis(self, session_id: str, analysis: dict) -> Optional[dict]:
        return self.update_session(session_id, {"analysis": analysis})

    def list_sessions(self) -> List[dict]:
        sessions = []
        for f in SESSIONS_DIR.glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                sessions.append({
                    "session_id": data.get("session_id", f.stem),
                    "project_name": data.get("project_name", ""),
                    "status": data.get("status", "analysis"),
                    "created_at": data.get("created_at", ""),
                    "updated_at": data.get("updated_at", ""),
                })
            except Exception as e:
                logger.warning("Failed to read bid session file %s: %s", f.name, e)
                continue
        sessions.sort(key=lambda s: s.get("updated_at") or s.get("created_at") or "", reverse=True)
        return sessions
