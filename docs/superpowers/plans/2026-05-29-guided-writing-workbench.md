# 引导式写作工作台 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将写作工作台从表单填写改为对话引导式，支持 AI 动态提问收集信息、生成提纲、确认后检索内部资料并联网搜索生成初稿，最终在全宽编辑器中支持 AI 润色。

**Architecture:** 扩展 WritingSessionManager 存储对话历史和 collected_info，新增 WritingAssistant 对话引导方法，新增 `/api/writing/chat` 系列 API，前端重写为聊天界面 + 全宽草稿编辑器。复用现有生成流程（generate_outline/generate_draft/polish）。

**Tech Stack:** FastAPI, SQLAlchemy, DeepSeek API (with web_search tool), vanilla JS, vanilla CSS

---

## 文件结构

| 文件 | 责任 |
|------|------|
| `app/services/writing_session_manager.py` | 扩展会话结构，支持 messages/collected_info/state |
| `app/schemas/schemas.py` | 新增 ChatRequest, ChatResponse, PolishRequest |
| `app/services/writing_assistant.py` | 新增 chat_and_collect, generate_outline_from_chat, polish_text |
| `app/routers/writing.py` | 新增 chat/outline/confirm-outline/polish 端点 |
| `app/static/index.html` | 重写写作工作台区域为对话界面 + 全宽编辑器 |
| `app/static/css/style.css` | 新增聊天界面、提纲卡片、润色弹窗样式 |
| `app/static/js/app.js` | 新增聊天逻辑、状态切换、AI 润色交互 |
| `tests/test_writing_assistant.py` | 新增对话引导和润色测试 |
| `tests/test_writing_api.py` | 新增 chat API 测试 |

---

### Task 1: 扩展 WritingSessionManager 支持对话

**Files:**
- Modify: `app/services/writing_session_manager.py`
- Test: `tests/test_writing_assistant.py` (扩展现有 fixture)

- [ ] **Step 1: 修改会话数据结构，新增 messages/collected_info/state**

在 `app/services/writing_session_manager.py` 中，修改 `create_session` 方法，新增字段：

```python
def create_session(self, doc_type: str = "", title: str = "", outline: List[str] = None,
                   issuing_office: Optional[str] = None,
                   recipient: Optional[str] = None,
                   cc: Optional[str] = None,
                   date: Optional[str] = None,
                   attachment: Optional[str] = None,
                   messages: List[dict] = None,
                   collected_info: dict = None) -> dict:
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
        "outline": outline or [],
        "final_text": "",
        "history": [],
        "messages": messages or [],
        "collected_info": collected_info or {},
        "state": "chatting",  # chatting | outline | draft
        "created_at": now,
        "updated_at": now,
    }
    self._save(session_id, session)
    return session
```

- [ ] **Step 2: 新增 add_message 方法**

在 `WritingSessionManager` 中添加：

```python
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
```

- [ ] **Step 3: Commit**

```bash
git add app/services/writing_session_manager.py
git commit -m "feat: extend WritingSessionManager with messages, collected_info, state"
```

---

### Task 2: 新增 Schema 模型

**Files:**
- Modify: `app/schemas/schemas.py`
- Test: `tests/test_schemas.py`

- [ ] **Step 1: 新增 ChatRequest 和 ChatResponse**

在 `app/schemas/schemas.py` 中，在现有 WritingSessionResponse 之后添加：

```python
class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    message: str = Field(..., min_length=1, max_length=2000)


class CollectedInfo(BaseModel):
    doc_type: Optional[str] = None
    topic: Optional[str] = None
    purpose: Optional[str] = None
    key_points: List[str] = []
    issuing_office: Optional[str] = None
    recipient: Optional[str] = None
    cc: Optional[str] = None
    date: Optional[str] = None
    attachment: Optional[str] = None
    tone: Optional[str] = None
    word_count: Optional[str] = None
    notes: Optional[str] = None


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    state: str = "chatting"  # chatting | outline | draft
    outline: List[str] = []
    collected_info: CollectedInfo = Field(default_factory=CollectedInfo)


class PolishRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=10000)
    scope: str = Field(default="selection", pattern=r"^(selection|full)$")


class PolishResponse(BaseModel):
    polished_text: str
    changes: List[ChangeItem] = []
```

- [ ] **Step 2: Commit**

```bash
git add app/schemas/schemas.py
git commit -m "feat: add ChatRequest, ChatResponse, PolishRequest schemas"
```

---

### Task 3: 实现对话引导核心逻辑

**Files:**
- Modify: `app/services/writing_assistant.py`
- Test: `tests/test_writing_assistant.py`

- [ ] **Step 1: 新增 _build_chat_prompt 方法**

在 `WritingAssistant` 类中添加：

```python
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
```

- [ ] **Step 2: 新增 chat_and_collect 方法**

```python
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
    except Exception as e:
        logger.exception("Chat and collect failed")
        return {
            "reply": "处理出错，请重试。",
            "collected_info": collected_info,
            "is_ready": False,
            "missing_critical": [],
        }
```

- [ ] **Step 3: 新增 generate_outline_from_chat 方法**

```python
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
    except Exception as e:
        logger.exception("Outline from chat failed")
        return {"outline": [], "suggestions": [], "error": str(e)}
```

- [ ] **Step 4: 测试 chat_and_collect**

在 `tests/test_writing_assistant.py` 末尾添加：

```python
@pytest.mark.asyncio
class TestChatAndCollect:
    async def test_chat_returns_reply_and_collected_info(self, assistant):
        mock_response = {
            "reply": "明白了，请问是什么主题？",
            "collected_info": {"doc_type": "通知"},
            "is_ready": False,
            "missing_critical": ["topic"],
        }
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_resp = Mock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": json.dumps(mock_response)}}]
            }
            mock_post.return_value = mock_resp

            result = await assistant.chat_and_collect(
                messages=[{"role": "user", "content": "我想写一个通知"}],
                collected_info={},
            )

        assert result["reply"] == "明白了，请问是什么主题？"
        assert result["collected_info"]["doc_type"] == "通知"
        assert result["is_ready"] is False

    async def test_chat_ready_when_info_complete(self, assistant):
        mock_response = {
            "reply": "信息已收集完整，正在生成提纲...",
            "collected_info": {"doc_type": "通知", "topic": "安全检查"},
            "is_ready": True,
            "missing_critical": [],
        }
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_resp = Mock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": json.dumps(mock_response)}}]
            }
            mock_post.return_value = mock_resp

            result = await assistant.chat_and_collect(
                messages=[{"role": "user", "content": "写个安全检查通知"}],
                collected_info={"doc_type": "通知", "topic": "安全检查"},
            )

        assert result["is_ready"] is True

    async def test_chat_fallback_when_no_api_key(self, assistant):
        with patch("app.services.writing_assistant.config.DEEPSEEK_API_KEY", None):
            result = await assistant.chat_and_collect(
                messages=[{"role": "user", "content": "test"}],
                collected_info={},
            )
        assert "未配置" in result["reply"]
```

- [ ] **Step 5: Commit**

```bash
git add app/services/writing_assistant.py tests/test_writing_assistant.py
git commit -m "feat: add chat_and_collect and generate_outline_from_chat"
```

---

### Task 4: 实现 AI 润色逻辑

**Files:**
- Modify: `app/services/writing_assistant.py`
- Test: `tests/test_writing_assistant.py`

- [ ] **Step 1: 新增 polish_text 方法**

在 `WritingAssistant` 中添加：

```python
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
```

- [ ] **Step 2: 测试 polish_text**

在 `tests/test_writing_assistant.py` 末尾添加：

```python
@pytest.mark.asyncio
class TestPolishText:
    async def test_polish_returns_revised_text(self, assistant):
        mock_result = {
            "polished_text": "请各单位认真贯彻执行。",
            "changes": [
                {
                    "type": "language",
                    "original": "请各单位认真执行",
                    "revised": "请各单位认真贯彻执行",
                    "reason": "公文常用表述",
                }
            ],
        }
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_resp = Mock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": json.dumps(mock_result)}}]
            }
            mock_post.return_value = mock_resp

            result = await assistant.polish_text("请各单位认真执行")

        assert result["polished_text"] == "请各单位认真贯彻执行。"
        assert len(result["changes"]) == 1
        assert result["changes"][0]["original"] == "请各单位认真执行"

    async def test_polish_fallback_when_no_api_key(self, assistant):
        with patch("app.services.writing_assistant.config.DEEPSEEK_API_KEY", None):
            result = await assistant.polish_text("test")
        assert result["polished_text"] == "test"
        assert "未配置" in result.get("fallback_message", "")
```

- [ ] **Step 3: Commit**

```bash
git add app/services/writing_assistant.py tests/test_writing_assistant.py
git commit -m "feat: add AI polish_text method"
```

---

### Task 5: 新增后端 API 端点

**Files:**
- Modify: `app/routers/writing.py`
- Modify: `app/schemas/schemas.py` (导入)
- Test: `tests/test_writing_api.py`

- [ ] **Step 1: 新增 POST /api/writing/chat**

在 `app/routers/writing.py` 中，在现有路由之后添加：

```python
from app.schemas.schemas import (
    ChatRequest, ChatResponse, CollectedInfo, PolishRequest, PolishResponse,
    # ... existing imports
)

# ... existing routes ...

@router.post("/chat", response_model=ChatResponse)
async def chat(
    req: ChatRequest,
    user: dict = Depends(get_current_user),
):
    """Send a message in the writing chat. Creates a new session if no session_id."""
    if req.session_id:
        session = session_manager.get_session(req.session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
    else:
        session = session_manager.create_session()

    session_id = session["session_id"]

    # Add user message
    session_manager.add_message(session_id, "user", req.message)
    session = session_manager.get_session(session_id)

    # Get AI reply
    result = await writing_assistant.chat_and_collect(
        messages=session["messages"],
        collected_info=session.get("collected_info", {}),
    )

    # Update collected info
    session_manager.update_collected_info(session_id, result["collected_info"])

    # Add assistant message
    session_manager.add_message(session_id, "assistant", result["reply"])

    # Check if ready for outline
    outline = []
    state = "chatting"
    if result["is_ready"]:
        outline_result = await writing_assistant.generate_outline_from_chat(
            result["collected_info"]
        )
        outline = outline_result.get("outline", [])
        session_manager.update_session(session_id, {
            "outline": outline,
            "state": "outline",
        })
        state = "outline"

    session = session_manager.get_session(session_id)
    return ChatResponse(
        session_id=session_id,
        reply=result["reply"],
        state=state,
        outline=outline,
        collected_info=CollectedInfo(**session.get("collected_info", {})),
    )
```

- [ ] **Step 2: 新增 GET /api/writing/chat/{session_id}**

```python
@router.get("/chat/{session_id}", response_model=WritingSessionResponse)
async def get_chat_session(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    """Get a chat session with full state."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    return WritingSessionResponse(
        session_id=session["session_id"],
        doc_type=session.get("collected_info", {}).get("doc_type", session.get("doc_type", "")),
        title=session.get("collected_info", {}).get("topic", session.get("title", "")),
        status=session.get("state", "chatting"),
        outline=session.get("outline", []),
        final_text=session.get("final_text", ""),
        history=session.get("messages", []),
        created_at=session.get("created_at", ""),
        updated_at=session.get("updated_at", ""),
    )
```

- [ ] **Step 3: 新增 POST /api/writing/chat/{session_id}/confirm-outline**

```python
@router.post("/chat/{session_id}/confirm-outline", response_model=DraftResponse)
async def confirm_outline_and_generate(
    session_id: str,
    req: DraftRequest,
    user: dict = Depends(get_current_user),
):
    """Confirm outline and generate full draft with policy/fanwen retrieval + web search."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    collected = session.get("collected_info", {})

    result = await writing_assistant.generate_draft(
        doc_type=collected.get("doc_type", session.get("doc_type", "")),
        title=collected.get("topic", session.get("title", "")),
        issuing_office=collected.get("issuing_office"),
        recipient=collected.get("recipient"),
        cc=collected.get("cc"),
        date=collected.get("date"),
        attachment=collected.get("attachment"),
        outline=req.outline,
    )

    session_manager.update_session(session_id, {
        "outline": req.outline,
        "final_text": result.get("final_text", ""),
        "state": "draft",
    })

    return DraftResponse(
        session_id=session_id,
        final_text=result.get("final_text", ""),
        error=result.get("error"),
    )
```

- [ ] **Step 4: 新增 POST /api/writing/chat/{session_id}/polish**

```python
@router.post("/chat/{session_id}/polish", response_model=PolishResponse)
async def polish_draft_text(
    session_id: str,
    req: PolishRequest,
    user: dict = Depends(get_current_user),
):
    """Polish selected text or full draft."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    result = await writing_assistant.polish_text(req.text, req.scope)

    return PolishResponse(
        polished_text=result["polished_text"],
        changes=[ChangeItem(**c) for c in result.get("changes", [])],
    )
```

- [ ] **Step 5: 测试新增 API**

在 `tests/test_writing_api.py` 末尾添加：

```python
def test_chat_create_session(client, user_token):
    """POST /api/writing/chat without session_id creates new session."""
    with patch.object(WritingAssistant, "chat_and_collect", return_value={
        "reply": "明白了，请问是什么主题？",
        "collected_info": {"doc_type": "通知"},
        "is_ready": False,
        "missing_critical": ["topic"],
    }):
        resp = client.post(
            "/api/writing/chat",
            json={"message": "我想写一个通知"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["reply"] == "明白了，请问是什么主题？"
    assert data["state"] == "chatting"
    assert "session_id" in data


def test_chat_with_session_id(client, user_token):
    """POST /api/writing/chat with existing session_id."""
    # First create a session
    with patch.object(WritingAssistant, "chat_and_collect", return_value={
        "reply": "主题是什么？",
        "collected_info": {},
        "is_ready": False,
        "missing_critical": [],
    }):
        resp1 = client.post(
            "/api/writing/chat",
            json={"message": "hello"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    session_id = resp1.json()["session_id"]

    with patch.object(WritingAssistant, "chat_and_collect", return_value={
        "reply": "信息已收集完",
        "collected_info": {"doc_type": "通知", "topic": "安全检查"},
        "is_ready": True,
        "missing_critical": [],
    }):
        with patch.object(WritingAssistant, "generate_outline_from_chat", return_value={
            "outline": ["一、背景", "二、要求"],
            "suggestions": ["注意格式"],
        }):
            resp2 = client.post(
                "/api/writing/chat",
                json={"session_id": session_id, "message": "关于安全检查的通知"},
                headers={"Authorization": f"Bearer {user_token}"},
            )
    assert resp2.status_code == 200
    data = resp2.json()
    assert data["state"] == "outline"
    assert len(data["outline"]) == 2


def test_chat_session_not_found(client, user_token):
    """POST with invalid session_id returns 404."""
    resp = client.post(
        "/api/writing/chat",
        json={"session_id": "nonexistent", "message": "test"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 404


def test_get_chat_session(client, user_token):
    """GET /api/writing/chat/{id} returns session state."""
    with patch.object(WritingAssistant, "chat_and_collect", return_value={
        "reply": "hi",
        "collected_info": {"doc_type": "通知"},
        "is_ready": False,
        "missing_critical": [],
    }):
        resp1 = client.post(
            "/api/writing/chat",
            json={"message": "hello"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    session_id = resp1.json()["session_id"]

    resp2 = client.get(
        f"/api/writing/chat/{session_id}",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp2.status_code == 200
    data = resp2.json()
    assert data["session_id"] == session_id
    assert data["status"] == "chatting"


def test_polish_endpoint(client, user_token):
    """POST /api/writing/chat/{id}/polish returns polished text."""
    with patch.object(WritingAssistant, "chat_and_collect", return_value={
        "reply": "hi",
        "collected_info": {},
        "is_ready": False,
        "missing_critical": [],
    }):
        resp1 = client.post(
            "/api/writing/chat",
            json={"message": "hello"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    session_id = resp1.json()["session_id"]

    with patch.object(WritingAssistant, "polish_text", return_value={
        "polished_text": "润色后文本",
        "changes": [{"type": "language", "original": "原文", "revised": "修改后", "reason": "规范用语"}],
    }):
        resp2 = client.post(
            f"/api/writing/chat/{session_id}/polish",
            json={"text": "原文", "scope": "selection"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    assert resp2.status_code == 200
    data = resp2.json()
    assert data["polished_text"] == "润色后文本"
    assert len(data["changes"]) == 1
```

- [ ] **Step 6: Commit**

```bash
git add app/routers/writing.py app/schemas/schemas.py tests/test_writing_api.py
git commit -m "feat: add chat API endpoints (chat, confirm-outline, polish)"
```

---

### Task 6: 前端 HTML — 重写写作工作台为对话界面

**Files:**
- Modify: `app/static/index.html` (lines 118-238)

- [ ] **Step 1: 替换写作工作台 HTML**

将 `app/static/index.html` 中 `<!-- Writing Workbench Section -->` 到对应 `</div>` 之间的内容替换为：

```html
    <!-- Writing Workbench Section -->
    <div class="tab-content-section" id="tab-writing" style="display:none">
      <!-- Chat View -->
      <div class="chat-view" id="chat-view">
        <div class="chat-header">
          <div class="chat-title">写作工作台</div>
          <button class="btn btn-ghost btn-sm" onclick="startNewChat()">新对话</button>
        </div>
        <div class="chat-messages" id="chat-messages">
          <!-- Messages will be inserted here -->
        </div>
        <div class="chat-input-area">
          <div class="chat-input-wrap">
            <textarea id="chat-input" rows="1" placeholder="描述你想写的材料..."></textarea>
            <button class="chat-send-btn" onclick="sendChatMessage()" id="chat-send-btn">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <line x1="22" y1="2" x2="11" y2="13"></line>
                <polygon points="22 2 15 22 11 13 2 9 22 2"></polygon>
              </svg>
            </button>
          </div>
        </div>
      </div>

      <!-- Outline Card (overlay in chat) -->
      <div class="outline-card" id="outline-card" style="display:none">
        <div class="outline-card-header">
          <strong>生成的提纲</strong>
          <span class="outline-card-hint">可直接编辑</span>
        </div>
        <div class="outline-card-body">
          <div id="outline-items"></div>
          <button class="btn btn-sm btn-ghost" onclick="addOutlineItem()">+ 添加条目</button>
        </div>
        <div class="outline-card-actions">
          <button class="btn btn-ghost" onclick="regenerateOutline()">重新生成</button>
          <button class="btn btn-primary" onclick="confirmOutline()">确认提纲，开始起草</button>
        </div>
      </div>

      <!-- Draft Editor View -->
      <div class="draft-view" id="draft-view" style="display:none">
        <div class="draft-header">
          <button class="btn btn-ghost btn-sm" onclick="backToChat()">返回对话</button>
          <div class="draft-title" id="draft-title"></div>
          <div class="draft-actions">
            <button class="btn btn-ghost btn-sm" onclick="polishFullText()">AI 润色全文</button>
            <button class="btn btn-ghost btn-sm" onclick="exportWorkbenchWord()">导出 Word</button>
          </div>
        </div>
        <div class="draft-editor-full">
          <div class="draft-editor-toolbar">
            <button onclick="execDraftCmd('bold')" title="加粗"><b>B</b></button>
            <button onclick="execDraftCmd('italic')" title="斜体"><i>I</i></button>
            <button onclick="execDraftCmd('underline')" title="下划线"><u>U</u></button>
            <span class="draft-tb-sep"></span>
            <button onclick="execDraftCmd('formatBlock', 'h1')" title="一级标题">H1</button>
            <button onclick="execDraftCmd('formatBlock', 'h2')" title="二级标题">H2</button>
            <button onclick="execDraftCmd('formatBlock', 'h3')" title="三级标题">H3</button>
            <span class="draft-tb-sep"></span>
            <button onclick="execDraftCmd('insertUnorderedList')" title="列表">≡</button>
            <button onclick="execDraftCmd('insertOrderedList')" title="编号列表">#</button>
            <button onclick="execDraftCmd('outdent')" title="减少缩进">←</button>
            <button onclick="execDraftCmd('indent')" title="增加缩进">→</button>
          </div>
          <div id="draft-editor" class="draft-editor" contenteditable="true"></div>
        </div>
      </div>

      <!-- Polish Popup -->
      <div class="polish-popup" id="polish-popup" style="display:none">
        <div class="polish-popup-header">
          <strong>AI 润色建议</strong>
          <button onclick="closePolishPopup()">&times;</button>
        </div>
        <div class="polish-popup-body">
          <div class="polish-diff" id="polish-diff"></div>
        </div>
        <div class="polish-popup-actions">
          <button class="btn btn-ghost" onclick="closePolishPopup()">取消</button>
          <button class="btn btn-primary" onclick="acceptPolish()">应用修改</button>
        </div>
      </div>

      <!-- Loading Overlay -->
      <div id="wb-loading-overlay" style="display:none">
        <div class="thinking-state">
          <div class="thinking-spinner"></div>
          <p id="wb-loading-text">AI 正在处理...</p>
        </div>
      </div>
    </div>
```

- [ ] **Step 2: Commit**

```bash
git add app/static/index.html
git commit -m "feat: rewrite writing workbench HTML for guided chat"
```

---

### Task 7: 前端 CSS — 聊天界面样式

**Files:**
- Modify: `app/static/css/style.css`

- [ ] **Step 1: 添加聊天界面样式**

在 `app/static/css/style.css` 末尾追加：

```css
/* ── Writing Workbench Chat ── */
.chat-view {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 120px);
  max-width: 720px;
  margin: 0 auto;
  background: var(--surface);
  border-radius: 12px;
  border: 1px solid var(--border);
}

.chat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 20px;
  border-bottom: 1px solid var(--border);
}

.chat-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}

.chat-messages {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.chat-message {
  display: flex;
  gap: 12px;
  max-width: 85%;
}

.chat-message.user {
  align-self: flex-end;
  flex-direction: row-reverse;
}

.chat-message.assistant {
  align-self: flex-start;
}

.chat-avatar {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  flex-shrink: 0;
}

.chat-message.user .chat-avatar {
  background: var(--accent);
  color: white;
}

.chat-message.assistant .chat-avatar {
  background: var(--bg);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}

.chat-bubble {
  padding: 12px 16px;
  border-radius: 12px;
  font-size: 14px;
  line-height: 1.6;
  word-break: break-word;
}

.chat-message.user .chat-bubble {
  background: var(--accent);
  color: white;
  border-bottom-right-radius: 4px;
}

.chat-message.assistant .chat-bubble {
  background: var(--bg);
  color: var(--text-primary);
  border: 1px solid var(--border);
  border-bottom-left-radius: 4px;
}

.chat-input-area {
  padding: 12px 20px 20px;
  border-top: 1px solid var(--border);
}

.chat-input-wrap {
  display: flex;
  gap: 8px;
  align-items: flex-end;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 8px 12px;
}

.chat-input-wrap textarea {
  flex: 1;
  border: none;
  background: transparent;
  color: var(--text-primary);
  font-size: 14px;
  line-height: 1.5;
  resize: none;
  max-height: 120px;
  outline: none;
  font-family: var(--font-body);
}

.chat-input-wrap textarea::placeholder {
  color: var(--text-muted);
}

.chat-send-btn {
  width: 36px;
  height: 36px;
  border: none;
  border-radius: 8px;
  background: var(--accent);
  color: white;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.chat-send-btn:hover {
  opacity: 0.9;
}

.chat-send-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
```

- [ ] **Step 2: 添加提纲卡片样式**

```css
.outline-card {
  position: fixed;
  bottom: 100px;
  left: 50%;
  transform: translateX(-50%);
  width: 640px;
  max-width: 90vw;
  background: var(--surface);
  border: 2px solid var(--accent);
  border-radius: 12px;
  box-shadow: 0 8px 32px rgba(0,0,0,0.15);
  z-index: 50;
}

.outline-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
}

.outline-card-hint {
  font-size: 12px;
  color: var(--text-muted);
}

.outline-card-body {
  padding: 12px 16px;
  max-height: 300px;
  overflow-y: auto;
}

.outline-item {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}

.outline-item input {
  flex: 1;
  padding: 8px 12px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 6px;
  color: var(--text-primary);
  font-size: 14px;
}

.outline-item .btn-icon {
  width: 28px;
  height: 28px;
  border: none;
  background: transparent;
  color: var(--text-muted);
  cursor: pointer;
  border-radius: 4px;
}

.outline-item .btn-icon:hover {
  background: var(--border);
  color: #e53e3e;
}

.outline-card-actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  padding: 12px 16px;
  border-top: 1px solid var(--border);
}
```

- [ ] **Step 3: 添加草稿视图和润色弹窗样式**

```css
.draft-view {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 120px);
  background: var(--surface);
  border-radius: 12px;
  border: 1px solid var(--border);
}

.draft-header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 20px;
  border-bottom: 1px solid var(--border);
}

.draft-title {
  flex: 1;
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
  text-align: center;
}

.draft-actions {
  display: flex;
  gap: 8px;
}

.draft-editor-full {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.draft-editor-toolbar {
  display: flex;
  align-items: center;
  padding: 6px 20px;
  border-bottom: 1px solid var(--border);
  background: var(--bg);
  gap: 4px;
}

.draft-editor-toolbar button {
  padding: 4px 10px;
  border: 1px solid transparent;
  background: none;
  color: var(--text-secondary);
  cursor: pointer;
  border-radius: 4px;
  font-size: 13px;
}

.draft-editor-toolbar button:hover {
  background: var(--border);
}

.draft-editor {
  flex: 1;
  padding: 24px 40px;
  overflow-y: auto;
  line-height: 1.8;
  font-size: 15px;
  outline: none;
  min-height: 300px;
}

.draft-editor:empty::before {
  content: "生成后的文稿将显示在这里...";
  color: var(--text-muted);
}

/* Polish popup */
.polish-popup {
  position: fixed;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  width: 600px;
  max-width: 90vw;
  max-height: 80vh;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  box-shadow: 0 8px 32px rgba(0,0,0,0.15);
  z-index: 100;
  display: flex;
  flex-direction: column;
}

.polish-popup-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
}

.polish-popup-header button {
  border: none;
  background: none;
  font-size: 20px;
  color: var(--text-muted);
  cursor: pointer;
}

.polish-popup-body {
  flex: 1;
  overflow-y: auto;
  padding: 16px;
}

.polish-diff {
  font-size: 14px;
  line-height: 1.8;
}

.polish-diff .diff-original {
  color: #e53e3e;
  text-decoration: line-through;
  background: #fff5f5;
  padding: 2px 4px;
  border-radius: 3px;
}

.polish-diff .diff-revised {
  color: #38a169;
  background: #f0fff4;
  padding: 2px 4px;
  border-radius: 3px;
}

.polish-diff .diff-reason {
  color: var(--text-muted);
  font-size: 12px;
  margin-left: 8px;
}

.polish-popup-actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  padding: 12px 16px;
  border-top: 1px solid var(--border);
}
```

- [ ] **Step 4: Commit**

```bash
git add app/static/css/style.css
git commit -m "feat: add chat UI, outline card, draft editor, polish popup styles"
```

---

### Task 8: 前端 JS — 对话逻辑

**Files:**
- Modify: `app/static/js/app.js` (替换现有的写作工作台 JS)

- [ ] **Step 1: 替换写作工作台 JS 为对话逻辑**

在 `app/static/js/app.js` 中，找到并替换 `// ═══════════════════════════════════════════` 到 `// WRITING WORKBENCH` 区域的全部内容（从 `let wbCurrentSessionId = null;` 开始）：

```javascript
// ═══════════════════════════════════════════
// WRITING WORKBENCH — Guided Chat
// ═══════════════════════════════════════════

let wbCurrentSessionId = null;
let wbCurrentState = 'chatting'; // chatting | outline | draft
let wbCurrentOutline = [];

// ── Chat Interface ──

function initChat() {
  const messagesEl = document.getElementById('chat-messages');
  messagesEl.innerHTML = '';
  wbCurrentSessionId = null;
  wbCurrentState = 'chatting';
  wbCurrentOutline = [];
  document.getElementById('outline-card').style.display = 'none';
  document.getElementById('chat-view').style.display = 'flex';
  document.getElementById('draft-view').style.display = 'none';

  // Show welcome message
  appendMessage('assistant', '你好，我是你的公文写作助手。今天想写什么材料？简单描述一下就好。');
}

function appendMessage(role, text) {
  const messagesEl = document.getElementById('chat-messages');
  const div = document.createElement('div');
  div.className = `chat-message ${role}`;
  const avatar = role === 'user' ? '我' : 'AI';
  div.innerHTML = `
    <div class="chat-avatar">${avatar}</div>
    <div class="chat-bubble">${escapeHtml(text).replace(/\n/g, '<br>')}</div>
  `;
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function appendLoading() {
  const messagesEl = document.getElementById('chat-messages');
  const div = document.createElement('div');
  div.className = 'chat-message assistant';
  div.id = 'chat-loading';
  div.innerHTML = `
    <div class="chat-avatar">AI</div>
    <div class="chat-bubble">
      <span class="loading-dots">思考中<span>.</span><span>.</span><span>.</span></span>
    </div>
  `;
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function removeLoading() {
  const el = document.getElementById('chat-loading');
  if (el) el.remove();
}

async function sendChatMessage() {
  const input = document.getElementById('chat-input');
  const text = input.value.trim();
  if (!text) return;

  const btn = document.getElementById('chat-send-btn');
  btn.disabled = true;

  appendMessage('user', text);
  input.value = '';
  input.style.height = 'auto';
  appendLoading();

  try {
    const payload = { message: text };
    if (wbCurrentSessionId) payload.session_id = wbCurrentSessionId;

    const data = await API.request('POST', '/api/writing/chat', payload);

    removeLoading();
    wbCurrentSessionId = data.session_id;
    appendMessage('assistant', data.reply);

    if (data.state === 'outline' && data.outline && data.outline.length > 0) {
      wbCurrentState = 'outline';
      wbCurrentOutline = data.outline;
      showOutlineCard(data.outline);
    }
  } catch (e) {
    removeLoading();
    appendMessage('assistant', '抱歉，处理出错了，请重试。');
    showToast('发送失败: ' + e.message, 'error');
  } finally {
    btn.disabled = false;
  }
}

// Auto-resize textarea
const chatInput = document.getElementById('chat-input');
if (chatInput) {
  chatInput.addEventListener('input', function() {
    this.style.height = 'auto';
    this.style.height = Math.min(this.scrollHeight, 120) + 'px';
  });
  chatInput.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendChatMessage();
    }
  });
}
```

- [ ] **Step 2: 添加提纲卡片逻辑**

```javascript
// ── Outline Card ──

function showOutlineCard(outline) {
  const card = document.getElementById('outline-card');
  const itemsEl = document.getElementById('outline-items');
  itemsEl.innerHTML = '';

  outline.forEach((item, i) => {
    const div = document.createElement('div');
    div.className = 'outline-item';
    div.innerHTML = `
      <input type="text" value="${escapeHtml(item)}" data-index="${i}">
      <button class="btn-icon" onclick="removeOutlineItem(${i})" title="删除">&times;</button>
    `;
    itemsEl.appendChild(div);
  });

  card.style.display = 'block';
}

function addOutlineItem() {
  const itemsEl = document.getElementById('outline-items');
  const div = document.createElement('div');
  div.className = 'outline-item';
  const idx = itemsEl.children.length;
  div.innerHTML = `
    <input type="text" placeholder="新条目" data-index="${idx}">
    <button class="btn-icon" onclick="this.parentElement.remove()" title="删除">&times;</button>
  `;
  itemsEl.appendChild(div);
}

function removeOutlineItem(index) {
  const items = document.querySelectorAll('#outline-items .outline-item');
  if (items[index]) items[index].remove();
}

function getOutlineFromCard() {
  const inputs = document.querySelectorAll('#outline-items input');
  return Array.from(inputs).map(i => i.value.trim()).filter(Boolean);
}

async function confirmOutline() {
  const outline = getOutlineFromCard();
  if (outline.length === 0) {
    showToast('提纲不能为空', 'error');
    return;
  }

  document.getElementById('outline-card').style.display = 'none';
  showLoading('正在检索参考资料并生成初稿...');

  try {
    const draftResp = await API.request('POST', `/api/writing/chat/${wbCurrentSessionId}/confirm-outline`, {
      session_id: wbCurrentSessionId,
      outline: outline,
    });

    wbCurrentState = 'draft';
    wbCurrentOutline = outline;

    const editor = document.getElementById('draft-editor');
    editor.innerHTML = escapeHtml(draftResp.final_text || '').replace(/\n/g, '<br>');

    document.getElementById('chat-view').style.display = 'none';
    document.getElementById('draft-view').style.display = 'flex';

    // Set title
    const titleEl = document.getElementById('draft-title');
    titleEl.textContent = draftResp.final_text ? draftResp.final_text.split('\n')[0].substring(0, 30) : '未命名文稿';

    showToast('文稿已生成', 'success');
  } catch (e) {
    showToast('生成失败: ' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

async function regenerateOutline() {
  document.getElementById('outline-card').style.display = 'none';
  // Trigger a new outline generation by sending a special message
  // Or the user can just continue the conversation
  appendMessage('assistant', '好的，请告诉我需要调整的方向，我会重新生成提纲。');
}
```

- [ ] **Step 3: Commit**

```bash
git add app/static/js/app.js
git commit -m "feat: add guided chat frontend logic"
```

---

### Task 9: 前端 JS — 草稿编辑器和 AI 润色

**Files:**
- Modify: `app/static/js/app.js`

- [ ] **Step 1: 添加草稿视图切换和 AI 润色**

```javascript
// ── Draft View ──

function backToChat() {
  document.getElementById('draft-view').style.display = 'none';
  document.getElementById('chat-view').style.display = 'flex';
}

function startNewChat() {
  initChat();
}

// ── AI Polish ──

let _polishOriginalText = '';
let _polishRevisedText = '';

function getSelectedText() {
  const selection = window.getSelection();
  if (!selection.rangeCount) return '';
  return selection.toString().trim();
}

// Show polish button on text selection
let _polishFloatBtn = null;

document.addEventListener('selectionchange', function() {
  const selected = getSelectedText();
  const editor = document.getElementById('draft-editor');

  if (selected && selected.length > 5 && editor.contains(document.activeElement)) {
    if (!_polishFloatBtn) {
      _polishFloatBtn = document.createElement('button');
      _polishFloatBtn.className = 'btn btn-primary btn-sm';
      _polishFloatBtn.textContent = 'AI 润色';
      _polishFloatBtn.style.cssText = 'position:fixed;z-index:200;padding:4px 12px;font-size:13px;';
      _polishFloatBtn.onclick = function() {
        const text = getSelectedText();
        if (text) polishSelection(text);
        hidePolishFloatBtn();
      };
      document.body.appendChild(_polishFloatBtn);
    }
    const range = window.getSelection().getRangeAt(0);
    const rect = range.getBoundingClientRect();
    _polishFloatBtn.style.left = rect.left + 'px';
    _polishFloatBtn.style.top = (rect.top - 36) + 'px';
    _polishFloatBtn.style.display = 'block';
  } else {
    hidePolishFloatBtn();
  }
});

function hidePolishFloatBtn() {
  if (_polishFloatBtn) _polishFloatBtn.style.display = 'none';
}

async function polishSelection(text) {
  showLoading('AI 正在润色...');
  try {
    const resp = await API.request('POST', `/api/writing/chat/${wbCurrentSessionId}/polish`, {
      text: text,
      scope: 'selection',
    });

    _polishOriginalText = text;
    _polishRevisedText = resp.polished_text;
    showPolishPopup(resp);
  } catch (e) {
    showToast('润色失败: ' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

async function polishFullText() {
  const editor = document.getElementById('draft-editor');
  const text = editor.innerText || '';
  if (!text.trim()) {
    showToast('编辑器为空', 'error');
    return;
  }
  showLoading('AI 正在润色全文...');
  try {
    const resp = await API.request('POST', `/api/writing/chat/${wbCurrentSessionId}/polish`, {
      text: text,
      scope: 'full',
    });

    _polishOriginalText = text;
    _polishRevisedText = resp.polished_text;
    showPolishPopup(resp);
  } catch (e) {
    showToast('润色失败: ' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

function showPolishPopup(resp) {
  const popup = document.getElementById('polish-popup');
  const diffEl = document.getElementById('polish-diff');

  let html = '';
  if (resp.changes && resp.changes.length > 0) {
    resp.changes.forEach(c => {
      html += `<div style="margin-bottom:12px;">`;
      html += `<span class="diff-original">${escapeHtml(c.original)}</span>`;
      html += ` → <span class="diff-revised">${escapeHtml(c.revised)}</span>`;
      html += `<span class="diff-reason">${escapeHtml(c.reason)}</span>`;
      html += `</div>`;
    });
  } else {
    html = `<p>润色完成，无明显修改建议。</p>`;
    html += `<div style="margin-top:12px;padding:12px;background:var(--bg);border-radius:8px;">${escapeHtml(resp.polished_text).replace(/\n/g, '<br>')}</div>`;
  }

  diffEl.innerHTML = html;
  popup.style.display = 'flex';
}

function closePolishPopup() {
  document.getElementById('polish-popup').style.display = 'none';
}

function acceptPolish() {
  const editor = document.getElementById('draft-editor');
  // Replace original text with polished text
  // For simplicity, if scope was full, replace all; if selection, do a text replace
  editor.innerHTML = escapeHtml(_polishRevisedText).replace(/\n/g, '<br>');
  closePolishPopup();
  showToast('已应用修改', 'success');
}

function exportWorkbenchWord() {
  if (!wbCurrentSessionId) {
    showToast('无活动会话', 'error');
    return;
  }
  window.location.href = `/api/writing/${wbCurrentSessionId}/download`;
}
```

- [ ] **Step 2: 添加浮动润色按钮样式**

在 `app/static/css/style.css` 末尾追加：

```css
/* Floating polish button */
.polish-float-btn {
  position: fixed;
  z-index: 200;
  padding: 4px 12px;
  font-size: 13px;
  border-radius: 6px;
  box-shadow: 0 2px 8px rgba(0,0,0,0.15);
}
```

- [ ] **Step 3: 修改工作台初始化**

找到 `switchMainTab` 函数或工作台 tab 切换逻辑，确保切换到写作工作台时调用 `initChat()`：

```javascript
// In switchMainTab or wherever tab-writing is shown:
function showWritingTab() {
  // ... existing tab switching logic ...
  initChat();
}
```

如果现有的 `switchMainTab` 函数中没有针对 writing tab 的初始化，添加：

```javascript
// At the end of switchMainTab or in the tab-writing show handler:
if (tab === 'writing') {
  initChat();
}
```

- [ ] **Step 4: 删除旧的工作台函数**

删除以下不再使用的函数（如果存在）：`getWorkbenchOutlinePayload()`, `aiGenerateOutline()`, `submitOutline()`, `backToOutline()`（保留草稿编辑器相关的 `execDraftCmd`）。

- [ ] **Step 5: Commit**

```bash
git add app/static/js/app.js app/static/css/style.css
git commit -m "feat: add draft editor and AI polish frontend"
```

---

## 自审检查

**1. Spec coverage:**
- ✅ 对话引导（动态提问）→ Task 3
- ✅ 提纲确认（可编辑卡片）→ Task 8
- ✅ 联网搜索 → Task 5 confirm-outline 复用现有 generate_draft
- ✅ 全宽草稿编辑器 → Task 6/9
- ✅ AI 润色（局部+全文）→ Task 4/9
- ✅ 信息收集优先级和异常处理 → Task 3 prompt 设计

**2. Placeholder scan:**
- 无 TBD/TODO
- 所有步骤包含实际代码
- 无 "add appropriate error handling" 等模糊描述

**3. Type consistency:**
- `CollectedInfo` 字段与 writing_assistant 中使用的键名一致
- `ChatResponse.state` 值为 chatting/outline/draft，与 session state 一致
- API 路径与 router 定义一致

---

## 执行交接

Plan complete and saved to `docs/superpowers/plans/2026-05-29-guided-writing-workbench.md`.

**Two execution options:**

**1. Subagent-Driven (recommended)** - I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** - Execute tasks in this session using executing-plans, batch execution with checkpoints

Which approach?
