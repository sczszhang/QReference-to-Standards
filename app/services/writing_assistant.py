import json
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app import config
from app.services.document_indexer import DocumentIndexer
from app.services.note_loader import NoteLoader

logger = logging.getLogger(__name__)

SESSIONS_DIR = config.DATA_DIR / "writing_sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)


class WritingAssistant:
    def __init__(self):
        self.note_loader = NoteLoader()
        self.indexer = DocumentIndexer()

    async def process(
        self,
        doc_type: str,
        input_method: str,
        content: str,
        options: dict,
    ) -> dict:
        if not config.DEEPSEEK_API_KEY:
            return {
                "session_id": str(uuid.uuid4()),
                "doc_type": doc_type,
                "input_method": input_method,
                "revised_text": content,
                "changes": [],
                "referenced_standards": [],
                "fallback_message": "[AI 功能未配置，请在环境变量中设置 DEEPSEEK_API_KEY]",
            }

        try:
            notes = self.note_loader.load_notes_for_options(doc_type, options)
            query = self._build_standard_query(doc_type, options, notes)
            standards = await self._retrieve_standards(query)

            prompt = self._build_prompt(doc_type, input_method, content, notes, standards)
            response_text = await self._call_llm(prompt)
            result = self._parse_response(response_text, doc_type, input_method)

            session_id = str(uuid.uuid4())
            result["session_id"] = session_id
            result["doc_type"] = doc_type
            result["input_method"] = input_method
            result["referenced_standards"] = result.get("referenced_standards", [])

            if input_method == "paste":
                changes = result.get("changes", [])
                result["changes"] = [c for c in changes if c.get("type") != "format"]

            self._save_session(session_id, result)
            return result

        except Exception as e:
            logger.exception("Writing assistant processing failed")
            return {
                "session_id": str(uuid.uuid4()),
                "doc_type": doc_type,
                "input_method": input_method,
                "revised_text": "[处理失败，请稍后重试]",
                "changes": [],
                "referenced_standards": [],
                "error": str(e),
            }

    @staticmethod
    def _build_standard_query(doc_type: str, options: dict, notes: dict) -> str:
        parts = [doc_type, "公文"]
        if options.get("check_format"):
            parts.append("格式")
        if options.get("check_language"):
            parts.append("用语")
        if options.get("check_errors"):
            parts.append("常见错误")
        # Clean the query: remove markdown chars that break FTS5
        query = " ".join(parts)
        import re
        query = re.sub(r"[#*\[\]()|><~^]", " ", query)
        query = re.sub(r"\s+", " ", query).strip()
        return query

    async def _retrieve_standards(self, query: str) -> List[dict]:
        """Retrieve standard clauses with a 15s timeout to avoid blocking."""
        import asyncio
        loop = asyncio.get_event_loop()
        try:
            results = await asyncio.wait_for(
                loop.run_in_executor(None, self._sync_retrieve_standards, query),
                timeout=15.0,
            )
            return results
        except asyncio.TimeoutError:
            logger.warning("Standard retrieval timed out after 15s, skipping")
            return []

    def _sync_retrieve_standards(self, query: str) -> List[dict]:
        results = self.indexer.search_chunks(query, top_k=5)
        filtered = []
        for r in results:
            doc_code = r.get("doc_code", "")
            if doc_code == "GB/T 9704" or "公文" in doc_code or "公文" in r.get("text", ""):
                filtered.append(r)
        return filtered

    def _build_prompt(
        self,
        doc_type: str,
        input_method: str,
        content: str,
        notes: dict,
        standards: List[dict],
    ) -> str:
        if input_method == "paste":
            route_instructions = (
                "用户提供了无格式的公文草稿。请根据文种要求润色内容，"
                "修正语言错误和逻辑问题。不需要指出'格式错误'（因为用户只是粘贴了纯文本）。"
            )
        else:
            route_instructions = (
                "用户上传了一份已有格式的公文。请全面检查格式问题、"
                "语言错误和逻辑问题，并给出修改建议。"
            )

        sections = []
        if notes.get("doc_type"):
            sections.append(f"【文种写作要求】\n{notes['doc_type']}")
        if notes.get("format"):
            sections.append(f"【格式规范】\n{notes['format']}")
        if notes.get("language"):
            sections.append(f"【用语规范】\n{notes['language']}")
        if notes.get("errors"):
            sections.append(f"【常见错误参考】\n{notes['errors']}")

        if standards:
            std_texts = []
            for s in standards:
                clause = s.get("clause_number", "")
                title = s.get("clause_title", "")
                text = s.get("text", "")
                std_texts.append(f"{s['doc_code']} {clause} {title}\n{text}")
            sections.append(f"【相关国家标准条款】\n" + "\n---\n".join(std_texts))

        notes_block = "\n\n".join(sections)

        prompt = f"""你是一个党政机关公文写作专家。请根据以下知识对用户的公文进行处理。

{notes_block}

---
用户输入方式：{input_method}
公文类型：{doc_type}

{route_instructions}

用户公文：
{content}

请输出 JSON，格式如下：
{{
  "revised_text": "修改后的完整公文文本",
  "changes": [
    {{
      "type": "format|language|logic|content",
      "original": "原文片段",
      "suggestion": "修改建议",
      "reason": "修改原因"
    }}
  ],
  "referenced_standards": [
    {{
      "doc_code": "标准编号",
      "clause_number": "条款号",
      "clause_title": "条款标题",
      "text": "条款内容"
    }}
  ]
}}
"""
        return prompt

    async def _call_llm(self, prompt: str) -> str:
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(
                f"{config.DEEPSEEK_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": config.DEEPSEEK_MODEL,
                    "messages": [
                        {"role": "system", "content": "你是一个党政机关公文写作专家。"},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.3,
                    "max_tokens": 8192,
                    "response_format": {"type": "json_object"},
                },
            )
            if response.status_code != 200:
                error_body = response.text
                raise RuntimeError(
                    f"DeepSeek API returned {response.status_code}: {error_body[:500]}"
                )
            data = response.json()
            return data["choices"][0]["message"]["content"] or ""

    @staticmethod
    def _parse_response(response_text: str, doc_type: str, input_method: str) -> dict:
        try:
            parsed = json.loads(response_text)
        except json.JSONDecodeError as e:
            logger.warning("Failed to parse LLM response as JSON: %s", e)
            return {
                "revised_text": "",
                "changes": [],
                "referenced_standards": [],
                "parse_error": str(e),
            }

        result = {
            "revised_text": parsed.get("revised_text", ""),
            "changes": [],
            "referenced_standards": [],
        }

        for change in parsed.get("changes", []):
            if not isinstance(change, dict):
                continue
            if all(k in change for k in ("type", "original", "suggestion", "reason")):
                result["changes"].append(change)

        for std in parsed.get("referenced_standards", []):
            if not isinstance(std, dict):
                continue
            if all(k in std for k in ("doc_code", "clause_number", "clause_title", "text")):
                result["referenced_standards"].append(std)

        return result

    def _save_session(self, session_id: str, result: dict) -> None:
        path = SESSIONS_DIR / f"{session_id}.json"
        try:
            path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            logger.exception("Failed to save session %s", session_id)

    @staticmethod
    def load_session(session_id: str) -> Optional[dict]:
        path = SESSIONS_DIR / f"{session_id}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            logger.exception("Failed to load session %s", session_id)
            return None
