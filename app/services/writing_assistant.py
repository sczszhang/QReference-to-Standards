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

    # ── Guided chat methods ──

    CHAT_SYSTEM_PROMPT = """你是党政机关公文写作引导助手。通过对话帮助用户明确写作需求。

【收集目标】（按优先级）：
P0-必收: 文种、主题
P1-重要: 写作目的、核心内容要点
P2-条件: 发文单位、主送机关、抄送机关、日期、附件说明（仅正式公文）
P3-可选: 语气风格、字数要求、特殊注意事项

【当前已收集】：
{collected_info}

【回复规则】：
1. 每次只问一个问题，语言自然口语化
2. 不要罗列清单式提问
3. 用户回答丰富时主动推进到下一个问题
4. 信息足够生成提纲时 is_ready 设为 true
5. 不要在回复中暴露 JSON 结构，只输出自然语言

【输出格式】（严格 JSON）：
{{
  "reply": "给用户的自然语言回复",
  "collected_info": {{更新后的结构化信息}},
  "is_ready": false,
  "missing_critical": []
}}

正式公文文种包括：通知、报告、请示、函、纪要、通报、批复、意见。
其他如工作总结、工作方案、计划等不属于正式公文，不需要收集发文单位等格式信息。"""

    def _build_chat_prompt(self, collected_info: dict, messages: List[dict]) -> str:
        info_str = json.dumps(collected_info, ensure_ascii=False, indent=2) if collected_info else "{}"
        return self.CHAT_SYSTEM_PROMPT.format(collected_info=info_str)

    async def chat_and_collect(self, messages: List[dict], collected_info: dict) -> dict:
        if not config.DEEPSEEK_API_KEY:
            return {
                "reply": "AI 功能未配置，请在环境变量中设置 DEEPSEEK_API_KEY。",
                "collected_info": collected_info,
                "is_ready": False,
                "missing_critical": ["doc_type", "topic"],
            }

        system_prompt = self._build_chat_prompt(collected_info, messages)
        api_messages = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            api_messages.append({"role": msg["role"], "content": msg["content"]})

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                response = await client.post(
                    f"{config.DEEPSEEK_BASE_URL}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": config.DEEPSEEK_MODEL,
                        "messages": api_messages,
                        "temperature": 0.5,
                        "max_tokens": 2048,
                        "response_format": {"type": "json_object"},
                    },
                )
            if response.status_code != 200:
                logger.warning("Chat API returned %s: %s", response.status_code, response.text[:500])
                return {
                    "reply": "服务暂时不可用，请稍后重试。",
                    "collected_info": collected_info,
                    "is_ready": False,
                    "missing_critical": [],
                }

            data = response.json()
            content = data["choices"][0]["message"]["content"] or "{}"
            parsed = json.loads(content)
            return {
                "reply": parsed.get("reply", "请继续描述您的需求。"),
                "collected_info": parsed.get("collected_info", collected_info),
                "is_ready": parsed.get("is_ready", False),
                "missing_critical": parsed.get("missing_critical", []),
            }
        except json.JSONDecodeError:
            logger.warning("Failed to parse chat response as JSON")
            return {
                "reply": "明白了，请继续。",
                "collected_info": collected_info,
                "is_ready": False,
                "missing_critical": [],
            }
        except Exception:
            logger.exception("Chat and collect failed")
            return {
                "reply": "处理出错，请重试。",
                "collected_info": collected_info,
                "is_ready": False,
                "missing_critical": [],
            }

    async def polish_text(self, text: str, scope: str = "selection") -> dict:
        if not config.DEEPSEEK_API_KEY:
            return {
                "polished_text": text,
                "changes": [],
                "fallback_message": "[AI 功能未配置]",
            }

        scope_desc = "选中的段落" if scope == "selection" else "全文"
        prompt = f"""你是一个党政机关公文写作专家。请对以下{scope_desc}进行润色。

要求：
1. 修正不通顺的语句和错别字
2. 确保用语规范、符合公文风格
3. 保持原有意思不变
4. 对于每处修改，说明修改原因

原文：
{text}

请输出 JSON，格式如下：
{{
  "polished_text": "润色后的完整文本",
  "changes": [
    {{
      "type": "language",
      "original": "原文片段",
      "revised": "修改后",
      "reason": "修改原因"
    }}
  ]
}}"""

        try:
            response_text = await self._call_llm(prompt)
            parsed = json.loads(response_text)
            return {
                "polished_text": parsed.get("polished_text", text),
                "changes": parsed.get("changes", []),
            }
        except Exception as e:
            logger.exception("Polish text failed")
            return {"polished_text": text, "changes": [], "error": str(e)}

    async def generate_outline_from_chat(self, collected_info: dict) -> dict:
        if not config.DEEPSEEK_API_KEY:
            return {"outline": [], "suggestions": [], "fallback_message": "[AI 功能未配置]"}

        try:
            doc_type = collected_info.get("doc_type", "")
            topic = collected_info.get("topic", "")
            notes = self.note_loader.load_doc_type_section(doc_type) if doc_type else ""

            query = f"{doc_type} {topic}"
            policies = await self._retrieve_by_type(query, "政策文件", top_k=3)
            fanwen = await self._retrieve_by_type(query, "范文", top_k=2)
            standards = await self._retrieve_standards(query)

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

            info_lines = []
            for key, label in [
                ("doc_type", "文种"), ("topic", "主题"), ("purpose", "写作目的"),
                ("key_points", "核心内容要点"), ("issuing_office", "发文单位"),
                ("recipient", "主送机关"), ("cc", "抄送机关"),
                ("date", "日期"), ("attachment", "附件说明"),
                ("tone", "语气风格"), ("word_count", "字数要求"), ("notes", "特殊要求"),
            ]:
                val = collected_info.get(key)
                if val:
                    if isinstance(val, list):
                        info_lines.append(f"{label}：{', '.join(val)}")
                    else:
                        info_lines.append(f"{label}：{val}")
            info_str = "\n".join(info_lines)

            prompt = f"""你是一个党政机关公文写作专家。请根据以下信息生成公文提纲。

{notes_block}

---
{info_str}

请输出 JSON，格式如下：
{{
  "outline": ["提纲条目1", "提纲条目2", ...],
  "suggestions": ["写作要点提示1", "写作要点提示2", ...]
}}

要求：
1. 提纲条目数量适中（4-8条）
2. 逻辑层次清晰
3. 结合政策文件和标准要求补充必要内容
"""

            response_text = await self._call_llm(prompt)
            parsed = json.loads(response_text)
            return {
                "outline": parsed.get("outline", []),
                "suggestions": parsed.get("suggestions", []),
            }
        except Exception:
            logger.exception("Outline from chat failed")
            return {"outline": [], "suggestions": [], "error": "Outline generation failed"}
