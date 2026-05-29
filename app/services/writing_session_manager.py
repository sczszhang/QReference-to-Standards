import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from app import config

logger = logging.getLogger(__name__)

SESSIONS_DIR = config.DATA_DIR / "writing_sessions" / "workbench"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)


class WritingSessionManager:
    """Manages writing sessions as JSON files."""

    def create_session(self, doc_type: str = "", title: str = "", outline: Optional[List[str]] = None,
                       issuing_office: Optional[str] = None,
                       recipient: Optional[str] = None,
                       cc: Optional[str] = None,
                       date: Optional[str] = None,
                       attachment: Optional[str] = None,
                       messages: Optional[List[dict]] = None,
                       collected_info: Optional[dict] = None,
                       state: str = "chatting") -> dict:
        session_id = str(uuid.uuid4())
        now = datetime.now().isoformat()
        session = {
            "session_id": session_id,
            "doc_type": doc_type,
            "title": title,
            "issuing_office": issuing_office,
            "recipient": recipient,
            "cc": cc,
            "date": date,
            "attachment": attachment,
            "outline": outline if outline is not None else [],
            "final_text": "",
            "history": [],
            "status": "outline",
            "messages": messages if messages is not None else [],
            "collected_info": collected_info if collected_info is not None else {},
            "state": state,
            "created_at": now,
            "updated_at": now,
        }
        self._save(session_id, session)
        return session

    def get_session(self, session_id: str) -> Optional[dict]:
        path = SESSIONS_DIR / f"{session_id}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            logger.exception("Failed to load session %s", session_id)
            return None

    def update_session(self, session_id: str, updates: dict) -> Optional[dict]:
        session = self.get_session(session_id)
        if not session:
            return None
        session.update(updates)
        session["updated_at"] = datetime.now().isoformat()
        self._save(session_id, session)
        return session

    def list_sessions(self) -> List[dict]:
        sessions = []
        for f in SESSIONS_DIR.glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                sessions.append({
                    "session_id": data.get("session_id", f.stem),
                    "title": data.get("title", ""),
                    "doc_type": data.get("doc_type", ""),
                    "status": data.get("status", "draft"),
                    "created_at": data.get("created_at", ""),
                    "updated_at": data.get("updated_at", ""),
                })
            except Exception as e:
                logger.warning("Failed to read session file %s: %s", f.name, e)
                continue
        sessions.sort(key=lambda s: s.get("updated_at") or s.get("created_at") or "", reverse=True)
        return sessions

    def delete_session(self, session_id: str) -> bool:
        path = SESSIONS_DIR / f"{session_id}.json"
        if path.exists():
            path.unlink()
            return True
        return False

    def add_message(self, session_id: str, role: str, content: str) -> Optional[dict]:
        session = self.get_session(session_id)
        if not session:
            return None
        session["messages"].append({"role": role, "content": content})
        session["updated_at"] = datetime.now().isoformat()
        self._save(session_id, session)
        return session

    def update_collected_info(self, session_id: str, info: dict) -> Optional[dict]:
        session = self.get_session(session_id)
        if not session:
            return None
        session["collected_info"].update(info)
        session["updated_at"] = datetime.now().isoformat()
        self._save(session_id, session)
        return session

    def update_state(self, session_id: str, state: str) -> Optional[dict]:
        session = self.get_session(session_id)
        if not session:
            return None
        session["state"] = state
        session["updated_at"] = datetime.now().isoformat()
        self._save(session_id, session)
        return session

    def _save(self, session_id: str, data: dict) -> None:
        path = SESSIONS_DIR / f"{session_id}.json"
        try:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            logger.exception("Failed to save session %s", session_id)
