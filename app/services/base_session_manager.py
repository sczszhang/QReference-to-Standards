import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)


class BaseSessionManager:
    """Shared base for JSON-file-backed session managers."""

    SESSIONS_DIR: Path  # set by subclass

    def get_session(self, session_id: str) -> Optional[dict]:
        path = self.SESSIONS_DIR / f"{session_id}.json"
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

    def delete_session(self, session_id: str) -> bool:
        path = self.SESSIONS_DIR / f"{session_id}.json"
        if path.exists():
            path.unlink()
            return True
        return False

    def _save(self, session_id: str, data: dict) -> None:
        path = self.SESSIONS_DIR / f"{session_id}.json"
        try:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            logger.exception("Failed to save session %s", session_id)
