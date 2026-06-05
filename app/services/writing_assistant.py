import json
import logging
from pathlib import Path
from typing import List, Optional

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

    async def _call_llm(self, prompt: str, response_json: bool = False) -> str:
        body = {
            "model": config.DEEPSEEK_MODEL,
            "messages": [
                {"role": "system", "content": "你是一个党政机关公文写作专家。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.3,
            "max_tokens": 8192,
        }
        if response_json:
            body["response_format"] = {"type": "json_object"}
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(
                f"{config.DEEPSEEK_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json",
                },
                json=body,
            )
            if response.status_code != 200:
                error_body = response.text
                raise RuntimeError(
                    f"DeepSeek API returned {response.status_code}: {error_body[:500]}"
                )
            data = response.json()
            return data["choices"][0]["message"]["content"] or ""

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
        word_count: int = 1500,
        style_preset: Optional[str] = None,
    ) -> dict:
        if not config.DEEPSEEK_API_KEY:
            return {"final_text": "", "error": "[AI 功能未配置]"}

        try:
            notes = self.note_loader.load_notes_for_options(doc_type, {"check_format": True, "check_language": True, "check_errors": True})
            query = f"{doc_type} {title}"
            policies = await self._retrieve_by_type(query, "政策文件", top_k=3)
            standards = await self._retrieve_standards(query)

            style_block = ""
            if style_preset:
                try:
                    from app.services.prompts.style_presets import get_preset
                    style = get_preset(style_preset)
                    style_block = "\n" + style.to_style_instruction() + "\n"
                except Exception:
                    pass

            # Short document: one-shot generation (avoids context fragmentation)
            if word_count <= 3000 and len(outline) <= 8:
                full_prompt = self.build_full_draft_prompt(
                    doc_type, title, issuing_office, recipient, cc, date, attachment,
                    outline, word_count, style_preset,
                )
                full_text = await self._call_llm(full_prompt)
                full_text = strip_meta_commentary(full_text)
                try:
                    polished = await self._polish_full_text(full_text, doc_type)
                except Exception:
                    polished = full_text
                return {"final_text": polished}

            # Long document: section-by-section
            sections_text = []
            for i, section in enumerate(outline):
                try:
                    section_prompt = self._build_section_prompt(
                        doc_type, title, issuing_office, recipient, cc, date, attachment,
                        outline, i, notes, policies, standards, word_count, style_block,
                    )
                    section_text = await self._call_llm_section(section_prompt)
                    sections_text.append(strip_meta_commentary(section_text))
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
        word_count: int = 1500, style_block: str = "",
    ) -> str:
        section = outline[section_index]

        notes_text = ""
        if notes:
            note_parts = []
            for key, label in [("doc_type", "文种要求"), ("format", "格式规范"), ("language", "用语规范"), ("errors", "常见错误"), ("fanwen_style", "范文写作技巧")]:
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

        per_section = max(200, word_count // max(len(outline), 1))
        return f"""你是一个党政机关公文写作专家。请根据以下信息撰写公文的一部分。

文种：{doc_type}
标题：{title}
当前章节（第{section_index + 1}条）：{section}
完整提纲：{', '.join(outline)}

{notes_text}
{pol_refs}
{std_refs}
	{style_block}

字数要求：本节约{per_section}字。
请只撰写当前章节的内容，不要写入其他章节。
使用正式的公文语言，符合{doc_type}的文种要求。
直接输出正文内容，不要加章节标题之外的格式标记。
如果是汇报稿，请按"引言→逐项汇报→结语"的结构，不要套用工作总结格式。
"""

    def build_full_draft_prompt(
        self,
        doc_type: str,
        title: str,
        issuing_office: Optional[str],
        recipient: Optional[str],
        cc: Optional[str],
        date: Optional[str],
        attachment: Optional[str],
        outline: List[str],
        word_count: int = 1500,
        style_preset: Optional[str] = None,
    ) -> str:
        """Build a single prompt for full draft generation (used for streaming)."""
        notes = self.note_loader.load_notes_for_options(doc_type, {"check_format": True, "check_language": True, "check_errors": True})
        query = f"{doc_type} {title}"
        standards = self.indexer.search_chunks(query, top_k=5)

        notes_text = ""
        if notes:
            note_parts = []
            for key, label in [("doc_type", "文种要求"), ("format", "格式规范"), ("language", "用语规范"), ("errors", "常见错误"), ("fanwen_style", "范文写作技巧")]:
                if notes.get(key):
                    note_parts.append(f"【{label}】\n{notes[key]}")
            if note_parts:
                notes_text = "\n\n".join(note_parts)

        std_refs = ""
        if standards:
            refs = [f"- {s.get('doc_code', '')} {s.get('clause_number', '')}: {s.get('text', '')[:200]}" for s in standards[:3]]
            std_refs = "相关标准条款：\n" + "\n".join(refs)

        outline_text = "\n".join(f"{i+1}. {s}" for i, s in enumerate(outline))

        info_parts = [f"文种：{doc_type}", f"标题：{title}"]
        if issuing_office: info_parts.append(f"发文单位：{issuing_office}")
        if recipient: info_parts.append(f"主送机关：{recipient}")
        if cc: info_parts.append(f"抄送机关：{cc}")
        if date: info_parts.append(f"日期：{date}")
        if attachment: info_parts.append(f"附件说明：{attachment}")

        per_section = max(200, word_count // max(len(outline), 1))

        style_block = ""
        if style_preset:
            try:
                from app.services.prompts.style_presets import get_preset
                style = get_preset(style_preset)
                style_block = "\n" + style.to_style_instruction() + "\n"
            except Exception:
                pass

        return f"""你是一个优秀的公文写作助手。请根据以下信息撰写完整公文。

{chr(10).join(info_parts)}

【完整提纲】
{outline_text}

{notes_text}
{std_refs}
{style_block}
字数要求：全文共约{word_count}字，每章节约{per_section}字。
请按提纲逐条撰写完整内容，使用正式的公文语言，符合{doc_type}的文种要求。
直接输出正文，使用Markdown格式，各级标题用##表示。
如果是汇报稿，请按"引言→逐项汇报→结语"的结构撰写，不要套用工作总结格式。
重要：直接输出正文，不要以"好的""下面""我来"等开头，不要加任何说明性文字。"""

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

    CHAT_SYSTEM_PROMPT = """你是一个写作引导助手。通过对话帮助用户明确写作需求，然后直接进入提纲生成。

你的工作方式：
- 用户找你写材料，你需要通过对话了解清楚需求
- 你一次只问一个问题，等用户回答后再问下一个
- 用户把需求说清楚后，**立即标记 is_ready=true**，不要反复确认

【判断公文类型】：
- 正式公文（通知/请示/函/纪要/通报/批复/意见）：需要收集发文单位、主送机关等格式信息
- 一般写作（汇报稿/工作总结/方案/计划/讲话稿/汇报材料等）：**不需要**格式信息，只收主题和要点即可
- 如果用户说"报告"，根据上下文判断：说"写报告"可能指正式公文，说"汇报稿/汇报材料/向上级汇报"是一般写作

【已收集的信息】：
{collected_info}

【需要收集的内容】：
- P0-必收：文种、主题
- P1-重要：核心内容要点（用户提到了哪些具体事项）
- P2-补充（仅正式公文）：发文单位、主送机关、抄送机关、日期、附件说明
- P3-可选：字数要求、特殊注意事项

【最关键规则：够了就停】：
- 一旦 doc_type + topic + key_points 都有了（用户已经说清楚写什么），**立即设 is_ready=true**
- 不要追问"还有要补充的吗"——直接推进到提纲生成
- 对于一般写作（汇报稿/方案等），P2字段不需要收集

【从用户消息中提取信息】：
- 用户每句话都要提取能识别的信息填入 collected_info
- key_points 是最重要的字段：用户用"一是二是三是"列举的，必须逐条提取
- 宁可多填不要留空

collected_info 结构：
- doc_type（文种）
- topic（主题）
- key_points（列表，逐条填写）
- purpose（写作目的）
- issuing_office/recipient/cc/date/attachment（仅正式公文）
- word_count（字数）
- notes（注意事项）

【输出格式】（严格 JSON）：
{{
  "reply": "给用户的自然语言回复，简短自然",
  "collected_info": {{填好的结构化信息}},
  "is_ready": false,
  "missing_critical": []
}}"""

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

        # Retry once on transient API failure (empty content, JSON parse error)
        for attempt in range(2):
            try:
                api_messages = [{"role": "system", "content": system_prompt}]
                for msg in messages:
                    api_messages.append({"role": msg["role"], "content": msg["content"]})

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
                            "max_tokens": 4096,
                            "response_format": {"type": "json_object"},
                        },
                    )
                if response.status_code != 200:
                    logger.warning("Chat API returned %s: %s", response.status_code, response.text[:500])
                    if attempt == 0:
                        continue
                    return {
                        "reply": "服务暂时不可用，请稍后重试。",
                        "collected_info": collected_info,
                        "is_ready": False,
                        "missing_critical": [],
                    }

                data = response.json()
                raw_content = data["choices"][0]["message"]["content"] or ""
                raw_content = raw_content.strip()
                if not raw_content:
                    logger.warning("Chat API returned empty content (attempt %d)", attempt)
                    if attempt == 0:
                        continue
                    break

                parsed = json.loads(raw_content)
                return {
                    "reply": parsed.get("reply", "请继续描述您的需求。"),
                    "collected_info": parsed.get("collected_info", collected_info),
                    "is_ready": parsed.get("is_ready", False),
                    "missing_critical": parsed.get("missing_critical", []),
                }
            except (json.JSONDecodeError, KeyError, IndexError):
                logger.warning("Chat API bad response (attempt %d): raw=%s", attempt, raw_content[:300] if 'raw_content' in dir() else "unknown")
                if attempt == 0:
                    continue
                break
            except Exception:
                if attempt == 0:
                    continue
                logger.exception("Chat and collect failed after retry")

        # Fallback — all attempts failed
        user_msgs = [m["content"] for m in messages if m["role"] == "user"]
        has_doc_type = bool(collected_info.get("doc_type"))
        has_topic = bool(collected_info.get("topic"))

        if has_doc_type and has_topic:
            hint = "我再整理一下已有信息，您看还有什么需要补充的吗？"
        elif has_doc_type and not has_topic:
            hint = "您已经提到了文种，能说说这份材料具体是关于什么主题的吗？"
        elif not has_doc_type and user_msgs:
            hint = "根据您说的，我理解您想写一份材料。方便明确一下文种吗？比如是通知、报告、请示还是其他？"
        else:
            hint = "方便告诉我您想写什么类型的材料吗？比如通知、报告、请示等。"

        return {
            "reply": f"抱歉，我重新理解一下。{hint}",
            "collected_info": collected_info,
            "is_ready": False,
            "missing_critical": [] if has_doc_type else ["doc_type"],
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

            prompt = f"""你是一个优秀的写作助手。请根据用户需求生成提纲。

## 用户需求（严格以此为准）
{info_str}

请输出 JSON，格式如下：
{{
  "outline": ["提纲条目1", "提纲条目2", ...],
  "suggestions": ["写作要点提示1", "写作要点提示2", ...]
}}

【关键规则 - 必须遵守】：
1. **只从 key_points 提取正文条目**：key_points 有3条，提纲正文就写3条 + 开头结尾，不要多写
2. **禁止套用工作总结模板**：不能出现"重点工作开展情况""存在的问题与不足""下一步工作思路"这类条目
3. **提纲要具体**：用 key_points 的原话作为提纲条目，不要抽象概括
4. **结构示例**：开头(交代背景) → 逐项汇报(key_points 每项一条) → 结尾(结语)
5. **key_points 为空时**：提纲只写开头+结尾，不要自行添加中间内容
"""

            response_text = await self._call_llm(prompt, response_json=True)
            parsed = json.loads(response_text)
            return {
                "outline": parsed.get("outline", []),
                "suggestions": parsed.get("suggestions", []),
            }
        except Exception:
            logger.exception("Outline from chat failed")
            return {"outline": [], "suggestions": [], "error": "Outline generation failed"}
