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

    # ── Writing Workbench methods ──

    async def generate_outline(
        self,
        doc_type: str,
        title: str,
        issuing_office: Optional[str],
        recipient: Optional[str],
        cc: Optional[str],
        date: Optional[str],
        attachment: Optional[str],
        outline: List[str],
    ) -> dict:
        if not config.DEEPSEEK_API_KEY:
            return {"outline": outline, "suggestions": [], "fallback_message": "[AI 功能未配置]"}

        try:
            notes = self.note_loader.load_doc_type_section(doc_type)

            query = f"{doc_type} {title} {' '.join(outline)}"
            policies = await self._retrieve_by_type(query, "政策文件", top_k=3)
            fanwen = await self._retrieve_by_type(query, "范文", top_k=2)
            standards = await self._retrieve_standards(query)

            prompt = self._build_outline_prompt(
                doc_type, title, issuing_office, recipient, cc, date, attachment,
                outline, notes, policies, fanwen, standards,
            )
            response_text = await self._call_llm(prompt)
            result = self._parse_outline_response(response_text, outline)
            return result
        except Exception as e:
            logger.exception("Outline generation failed")
            return {"outline": outline, "suggestions": [], "error": str(e)}

    @staticmethod
    def _build_outline_prompt(
        doc_type: str, title: str, issuing_office: Optional[str], recipient: Optional[str],
        cc: Optional[str], date: Optional[str], attachment: Optional[str],
        outline: List[str], notes: str, policies: List[dict], fanwen: List[dict], standards: List[dict],
    ) -> str:
        sections = []
        if notes:
            sections.append(f"【文种写作要求】\n{notes}")
        if policies:
            pol_texts = [f"{p.get('doc_code', '')}\n{p.get('text', '')}" for p in policies]
            sections.append(f"【相关政策参考】\n" + "\n---\n".join(pol_texts))
        if fanwen:
            fw_texts = [f.get('text', '')[:300] for f in fanwen]
            sections.append(f"【同类范文参考】\n" + "\n---\n".join(fw_texts))
        if standards:
            std_texts = [f"{s['doc_code']} {s.get('clause_number', '')}\n{s.get('text', '')}" for s in standards[:3]]
            sections.append(f"【相关国家标准】\n" + "\n---\n".join(std_texts))

        notes_block = "\n\n".join(sections)

        user_info = []
        if issuing_office: user_info.append(f"发文单位：{issuing_office}")
        if recipient: user_info.append(f"主送机关：{recipient}")
        if cc: user_info.append(f"抄送机关：{cc}")
        if date: user_info.append(f"日期：{date}")
        if attachment: user_info.append(f"附件说明：{attachment}")
        user_info_str = "\n".join(user_info)

        outline_str = "\n".join(f"- {p}" for p in outline)

        prompt = f"""你是一个党政机关公文写作专家。请根据以下信息优化公文提纲。

{notes_block}

---
文种：{doc_type}
标题：{title}
{user_info_str}

用户初步提纲：
{outline_str}

请输出 JSON，格式如下：
{{
  "outline": ["优化后的提纲条目1", "优化后的提纲条目2", ...],
  "suggestions": ["写作要点提示1", "写作要点提示2", ...]
}}

要求：
1. 保持提纲条目数量与用户输入大致相同
2. 每条提纲包含写作要点提示
3. 确保逻辑层次合理
4. 结合政策文件和标准要求补充必要内容
"""
        return prompt

    @staticmethod
    def _parse_outline_response(response_text: str, original_outline: List[str]) -> dict:
        try:
            parsed = json.loads(response_text)
            return {
                "outline": parsed.get("outline", original_outline),
                "suggestions": parsed.get("suggestions", []),
            }
        except json.JSONDecodeError:
            logger.warning("Failed to parse outline response as JSON")
            return {"outline": original_outline, "suggestions": []}

    async def generate_draft(
        self,
        doc_type: str,
        title: str,
        issuing_office: Optional[str],
        recipient: Optional[str],
        cc: Optional[str],
        date: Optional[str],
        attachment: Optional[str],
        outline: List[str],
    ) -> dict:
        if not config.DEEPSEEK_API_KEY:
            return {"final_text": "", "error": "[AI 功能未配置]"}

        try:
            notes = self.note_loader.load_notes_for_options(doc_type, {"check_format": True, "check_language": True, "check_errors": True})
            query = f"{doc_type} {title}"
            policies = await self._retrieve_by_type(query, "政策文件", top_k=3)
            standards = await self._retrieve_standards(query)

            sections_text = []
            for i, section in enumerate(outline):
                try:
                    section_prompt = self._build_section_prompt(
                        doc_type, title, issuing_office, recipient, cc, date, attachment,
                        outline, i, notes, policies, standards,
                    )
                    section_text = await self._call_llm_section(section_prompt)
                    sections_text.append(section_text)
                except Exception as e:
                    logger.warning("Section %d generation failed: %s", i, e)
                    sections_text.append(f"（第{i + 1}节生成失败，请重试）")

            full_text = "\n\n".join(sections_text)
            try:
                polished = await self._polish_full_text(full_text, doc_type)
            except Exception:
                logger.warning("Polish failed, using unpolished text")
                polished = full_text
            return {"final_text": polished}
        except Exception as e:
            logger.exception("Draft generation failed")
            return {"final_text": "", "error": str(e)}

    @staticmethod
    def _build_section_prompt(
        doc_type: str, title: str, issuing_office: Optional[str], recipient: Optional[str],
        cc: Optional[str], date: Optional[str], attachment: Optional[str],
        outline: List[str], section_index: int, notes: dict, policies: List[dict], standards: List[dict],
    ) -> str:
        section = outline[section_index]

        notes_text = ""
        if notes:
            note_parts = []
            for key, label in [("doc_type", "文种要求"), ("format", "格式规范"), ("language", "用语规范"), ("errors", "常见错误")]:
                if notes.get(key):
                    note_parts.append(f"【{label}】\n{notes[key]}")
            if note_parts:
                notes_text = "\n\n".join(note_parts)

        pol_refs = ""
        if policies:
            refs = [f"- {p.get('doc_code', '')}: {p.get('text', '')[:200]}" for p in policies[:2]]
            pol_refs = "相关政策参考：\n" + "\n".join(refs)

        std_refs = ""
        if standards:
            refs = [f"- {s['doc_code']} {s.get('clause_number', '')}: {s.get('text', '')[:200]}" for s in standards[:3]]
            std_refs = "相关标准条款：\n" + "\n".join(refs)

        return f"""你是一个党政机关公文写作专家。请根据以下信息撰写公文的一部分。

文种：{doc_type}
标题：{title}
当前章节（第{section_index + 1}条）：{section}
完整提纲：{', '.join(outline)}

{notes_text}
{pol_refs}
{std_refs}

请只撰写当前章节的内容，不要写入其他章节。
使用正式的公文语言，符合{doc_type}的文种要求。
直接输出正文内容，不要加章节标题之外的格式标记。
"""

    async def _call_llm_section(self, prompt: str) -> str:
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
                    "max_tokens": 4096,
                },
            )
            if response.status_code != 200:
                raise RuntimeError(f"DeepSeek API returned {response.status_code}: {response.text[:500]}")
            data = response.json()
            return data["choices"][0]["message"]["content"] or ""

    async def _polish_full_text(self, text: str, doc_type: str) -> str:
        prompt = f"""你是一个党政机关公文写作专家。请对以下{doc_type}全文进行通顺润色，检查逻辑连贯性。
要求：
1. 保持原有内容和结构不变
2. 修正不通顺的语句
3. 确保段落之间过渡自然
4. 统一术语和表述风格

全文：
{text}

请直接输出润色后的完整文本，不要加任何额外说明。"""
        return await self._call_llm_section(prompt)

    async def _retrieve_by_type(self, query: str, doc_type: str, top_k: int = 3) -> List[dict]:
        """Retrieve documents filtered by type."""
        import asyncio
        loop = asyncio.get_event_loop()
        try:
            results = await asyncio.wait_for(
                loop.run_in_executor(None, self._sync_retrieve_by_type, query, doc_type, top_k),
                timeout=8.0,
            )
            return results
        except asyncio.TimeoutError:
            logger.warning("Type retrieval timed out for %s", doc_type)
            return []

    def _sync_retrieve_by_type(self, query: str, doc_type: str, top_k: int) -> List[dict]:
        return self.indexer.search_by_type(query, doc_type, top_k=top_k)
