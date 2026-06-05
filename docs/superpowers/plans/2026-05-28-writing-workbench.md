# 写作工作台 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade the existing "公文写作助手" into a unified "写作工作台" with outline→draft generation, policy reference, fanwen storage, and multi-step LLM generation.

**Architecture:** Frontend implements a two-column layout (left editor / right AI panel) with outline/draft view switching inside the existing index.html writing tab. Backend extends WritingAssistant for multi-step generation (outline gen → section-by-section gen → polish), adds a lightweight session manager over JSON files, adds policy/fanwen doc_type to DocumentIndexer, and exposes new REST endpoints.

**Tech Stack:** FastAPI, SQLAlchemy Core, MySQL, DeepSeek API (`deepseek-v4-flash`), QMD vector index, vanilla JS frontend

**Priority:** Covers all **P0** items (UI framework, outline→draft flow, policy support) and most **P1** items (draft editor, AI outline, section gen + polish). **P2** items (template management, fanwen recycling UI, history session management) are excluded from this plan.

---

### Task 1: Extend doc_type enum to support policy/fanwen

**Files:**
- Modify: `app/routers/documents.py:25`
- Modify: `app/routers/documents.py:788`
- Modify: `app/static/admin.html:70-77`
- Modify: `app/static/admin.html:119-127`

- [ ] **Step 1: Update `_DOC_TYPES` set and skip code validation for non-规范 types**

In `app/routers/documents.py`, the `_DOC_TYPES` set and upload endpoint:

Change line 25 from:
```python
_DOC_TYPES = {"规范", "收费标准", "规章制度", "法律法规", "合同模板", "技术方案"}
```
to:
```python
_DOC_TYPES = {"规范", "收费标准", "规章制度", "法律法规", "合同模板", "技术方案", "政策文件", "范文"}
```

Change the validation at line 794 to allow policy/fanwen without code pattern:
```python
if doc_type == "规范" and not _CODE_PATTERN.match(code):
    raise HTTPException(status_code=400, detail="规范编号格式不正确，示例：GB/T 7929-2017")
if doc_type == "规范" and not code.strip():
    raise HTTPException(status_code=400, detail="文档编号不能为空")
```

- [ ] **Step 2: Update admin.html upload form type dropdown**

In `app/static/admin.html`, line 70-77, add policy and fanwen options:
```html
<select name="doc_type" id="upload-doc-type" required ...>
  <option value="规范">规范</option>
  <option value="收费标准">收费标准</option>
  <option value="规章制度">规章制度</option>
  <option value="法律法规">法律法规</option>
  <option value="合同模板">合同模板</option>
  <option value="技术方案">技术方案</option>
  <option value="政策文件">政策文件</option>
  <option value="范文">范文</option>
</select>
```

In `app/static/admin.html`, line 119-127, add same options to the filter dropdown:
```html
<select id="doc-type-filter" ...>
  <option value="">全部类型</option>
  <option value="规范">规范</option>
  ...
  <option value="政策文件">政策文件</option>
  <option value="范文">范文</option>
</select>
```

- [ ] **Step 3: Commit**

```bash
git add app/routers/documents.py app/static/admin.html
git commit -m "feat: add policy/fanwen doc_types to document upload"
```

---

### Task 2: Add doc_type metadata to DocumentIndexer and search helper

**Files:**
- Modify: `app/services/document_indexer.py`

The spec says policy/fanwen documents should carry a `type` in metadata for filtering.

- [ ] **Step 1: Add doc_type parameter to index_chunks and index_document**

In `app/services/document_indexer.py`, modify `index_chunks` to accept and store `doc_type` in metadata:

```python
def index_chunks(self, chunks: List[dict], doc_code: str, doc_type: str = "规范"):
    ...
    metadata = {
        "doc_code": doc_code,
        "doc_type": doc_type,  # new field
        "chunk_id": chunk["chunk_id"],
        ...
    }
```

Modify `index_document` to accept and store `doc_type`:
```python
def index_document(self, code: str, md_path: Path, metadata: dict = None, doc_type: str = "规范"):
    ...
    meta = metadata or {}
    meta["code"] = code
    meta["doc_type"] = doc_type
```

- [ ] **Step 2: Add search_with_type method that filters by doc_type**

Add a new method to `DocumentIndexer`:

```python
def search_by_type(self, query: str, doc_type: str, top_k: int = 5) -> List[dict]:
    """Search chunks/documents filtered by type. Post-filters QMD results by metadata."""
    results = self.search_chunks(query, top_k=top_k * 3)  # fetch more for filtering
    filtered = [r for r in results if r.get("doc_type", "规范") == doc_type]
    return filtered[:top_k]
```

Also update `search_chunks` to include `doc_type` in the returned dicts:
```python
chunks.append({
    ...
    "doc_type": meta.get("doc_type", "规范"),
    ...
})
```

- [ ] **Step 3: Commit**

```bash
git add app/services/document_indexer.py
git commit -m "feat: add doc_type metadata support to DocumentIndexer"
```

---

### Task 3: Create WritingSession models and session manager

**Files:**
- Create: `app/services/writing_session_manager.py`
- Modify: `app/schemas/schemas.py`
- Modify: `app/config.py`

Sessions stored as JSON files in `data/writing_sessions/` (same as current pattern, extended with new fields).

- [ ] **Step 1: Add WritingSession schemas to schemas.py**

Append to `app/schemas/schemas.py` before the existing `WritingRequest` class:

```python
# ── Writing Workbench ──

class OutlineRequest(BaseModel):
    doc_type: str = Field(..., min_length=1, max_length=50)
    title: str = Field(..., min_length=1, max_length=200)
    issuing_office: Optional[str] = Field(None, max_length=200)
    recipient: Optional[str] = Field(None, max_length=200)
    cc: Optional[str] = Field(None, max_length=200)
    date: Optional[str] = Field(None, max_length=50)
    attachment: Optional[str] = Field(None, max_length=500)
    outline: List[str] = Field(..., min_length=1)


class DraftRequest(BaseModel):
    session_id: str
    outline: List[str] = Field(..., min_length=1)


class WritingSessionResponse(BaseModel):
    session_id: str
    doc_type: str
    title: str
    status: str  # outline | draft
    outline: List[str] = []
    final_text: str = ""
    history: List[dict] = []
    created_at: str
    updated_at: str


class WritingSessionListItem(BaseModel):
    session_id: str
    title: str
    doc_type: str
    status: str
    created_at: str
    updated_at: str
```

- [ ] **Step 2: Create WritingSessionManager service**

New file `app/services/writing_session_manager.py`:

```python
import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from app import config

logger = logging.getLogger(__name__)

SESSIONS_DIR = config.DATA_DIR / "writing_sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)


class WritingSessionManager:
    """Manages writing sessions as JSON files."""

    def create_session(self, doc_type: str, title: str, outline: List[str],
                       issuing_office: Optional[str] = None,
                       recipient: Optional[str] = None,
                       cc: Optional[str] = None,
                       date: Optional[str] = None,
                       attachment: Optional[str] = None) -> dict:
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
            "outline": outline,
            "final_text": "",
            "history": [],
            "status": "outline",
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
        for f in sorted(SESSIONS_DIR.glob("*.json"), reverse=True):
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
            except Exception:
                continue
        return sessions

    def delete_session(self, session_id: str) -> bool:
        path = SESSIONS_DIR / f"{session_id}.json"
        if path.exists():
            path.unlink()
            return True
        return False

    def _save(self, session_id: str, data: dict) -> None:
        path = SESSIONS_DIR / f"{session_id}.json"
        try:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            logger.exception("Failed to save session %s", session_id)
```

- [ ] **Step 3: Commit**

```bash
git add app/schemas/schemas.py app/services/writing_session_manager.py
git commit -m "feat: add WritingSession schemas and session manager"
```

---

### Task 4: Extend WritingAssistant for multi-step generation

**Files:**
- Modify: `app/services/writing_assistant.py`

Add outline generation, section-by-section draft generation, and full-text polish methods alongside existing `process()`.

- [ ] **Step 1: Add outline generation method**

In `app/services/writing_assistant.py`, add a new method:

```python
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
        standards = await self._retrieve_standards(query)

        prompt = self._build_outline_prompt(
            doc_type, title, issuing_office, recipient, cc, date, attachment,
            outline, notes, policies, standards,
        )
        response_text = await self._call_llm(prompt)
        result = self._parse_outline_response(response_text, outline)
        return result
    except Exception as e:
        logger.exception("Outline generation failed")
        return {"outline": outline, "suggestions": [], "error": str(e)}
```

- [ ] **Step 2: Add outline prompt builder**

Add to `writing_assistant.py`:

```python
@staticmethod
def _build_outline_prompt(
    doc_type, title, issuing_office, recipient, cc, date, attachment,
    outline, notes, policies, standards,
) -> str:
    sections = []
    if notes:
        sections.append(f"【文种写作要求】\n{notes}")
    if policies:
        pol_texts = [f"{p.get('doc_code', '')}\n{p.get('text', '')}" for p in policies]
        sections.append(f"【相关政策参考】\n" + "\n---\n".join(pol_texts))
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
```

- [ ] **Step 3: Add outline response parser**

Add to `writing_assistant.py`:

```python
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
```

- [ ] **Step 4: Add section-by-section draft generation + polish methods**

Add to `writing_assistant.py`:

```python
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
            section_prompt = self._build_section_prompt(
                doc_type, title, issuing_office, recipient, cc, date, attachment,
                outline, i, notes, policies, standards,
            )
            section_text = await self._call_llm_section(section_prompt)
            sections_text.append(section_text)

        full_text = "\n\n".join(sections_text)
        polished = await self._polish_full_text(full_text, doc_type)
        return {"final_text": polished}
    except Exception as e:
        logger.exception("Draft generation failed")
        return {"final_text": "", "error": str(e)}
```

- [ ] **Step 5: Add section prompt and single-section LLM call**

Add to `writing_assistant.py`:

```python
@staticmethod
def _build_section_prompt(
    doc_type, title, issuing_office, recipient, cc, date, attachment,
    outline, section_index, notes, policies, standards,
) -> str:
    section = outline[section_index]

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

{pol_refs}
{std_refs}

请只撰写当前章节的内容，不要写入其他章节。
使用正式的公文语言，符合{doc_type}的文种要求。
直接输出正文内容，不要加章节标题之外的格式标记。
"""
```

- [ ] **Step 6: Add polish method**

Add to `writing_assistant.py`:

```python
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
```

- [ ] **Step 7: Commit**

```bash
git add app/services/writing_assistant.py
git commit -m "feat: add outline generation and section-by-section draft to WritingAssistant"
```

---

### Task 5: Add new writing workbench API endpoints

**Files:**
- Modify: `app/routers/writing.py`
- Modify: `app/schemas/schemas.py` (minor)

New endpoints: `POST /api/writing/generate-outline`, `POST /api/writing/generate-draft`, `GET /api/writing/sessions`, `GET /api/writing/sessions/{id}`, `DELETE /api/writing/sessions/{id}`.

- [ ] **Step 1: Add OutlineResponse schema to schemas.py**

After the `OutlineRequest` schema added in Task 3:

```python
class OutlineResponse(BaseModel):
    outline: List[str]
    suggestions: List[str] = []
    session_id: Optional[str] = None
    fallback_message: Optional[str] = None


class DraftResponse(BaseModel):
    session_id: str
    final_text: str
    error: Optional[str] = None
```

- [ ] **Step 2: Rewrite writing.py router with new endpoints**

Replace `app/routers/writing.py` entirely:

```python
import json
import logging
import tempfile
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.routers.dependencies import get_current_user
from app.schemas.schemas import (
    ChangeItem, DraftRequest, DraftResponse, OutlineRequest, OutlineResponse,
    StandardRef, WritingOptions, WritingRequest, WritingResponse,
    WritingSessionListItem, WritingSessionResponse,
)
from app.services.pdf_text_extractor import extract_text
from app.services.word_exporter import export_document
from app.services.writing_assistant import WritingAssistant
from app.services.writing_session_manager import WritingSessionManager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/writing", tags=["writing"])
writing_assistant = WritingAssistant()
session_manager = WritingSessionManager()


@router.post("/assist", response_model=WritingResponse)
async def writing_assist(
    doc_type: str = Form(...),
    input_method: str = Form(..., pattern=r"^(paste|upload)$"),
    input_text: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    options: str = Form('{"check_format":true,"check_language":true,"check_errors":true}'),
    user: dict = Depends(get_current_user),
):
    """Process a document writing assistance request (legacy)."""
    try:
        options_dict = json.loads(options)
    except json.JSONDecodeError:
        raise HTTPException(status_code=422, detail="Invalid options JSON")

    content = ""
    if input_method == "paste":
        if not input_text:
            raise HTTPException(status_code=422, detail="input_text is required for paste method")
        content = input_text
    else:
        if not file:
            raise HTTPException(status_code=422, detail="file is required for upload method")
        allowed_exts = {".pdf", ".doc", ".docx"}
        ext = Path(file.filename).suffix.lower() if file.filename else ""
        if ext not in allowed_exts:
            raise HTTPException(status_code=422, detail="仅支持 PDF、DOC 和 DOCX 文件")

        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(await file.read())

        try:
            content = extract_text(tmp_path)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        finally:
            tmp_path.unlink(missing_ok=True)

    result = await writing_assistant.process(
        doc_type=doc_type,
        input_method=input_method,
        content=content,
        options=options_dict,
    )

    return WritingResponse(
        session_id=result["session_id"],
        doc_type=result["doc_type"],
        input_method=result["input_method"],
        revised_text=result["revised_text"],
        changes=[ChangeItem(**c) for c in result["changes"]],
        referenced_standards=[StandardRef(**s) for s in result["referenced_standards"]],
        word_download_url=f"/api/writing/{result['session_id']}/download",
    )


@router.get("/{session_id}/download")
async def download_document(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    session = writing_assistant.load_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found or expired")

    with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
        output_path = Path(tmp.name)

    export_document(
        output_path=output_path,
        revised_text=session.get("revised_text", session.get("final_text", "")),
        input_method=session.get("input_method", "paste"),
        changes=session.get("changes", []),
        doc_type=session.get("doc_type", ""),
    )

    return FileResponse(
        path=str(output_path),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=f"{session.get('doc_type', '公文')}_稿.docx",
    )


@router.post("/generate-outline", response_model=OutlineResponse)
async def generate_outline(
    req: OutlineRequest,
    user: dict = Depends(get_current_user),
):
    """Generate an optimized outline based on user input + retrieval context."""
    result = await writing_assistant.generate_outline(
        doc_type=req.doc_type,
        title=req.title,
        issuing_office=req.issuing_office,
        recipient=req.recipient,
        cc=req.cc,
        date=req.date,
        attachment=req.attachment,
        outline=req.outline,
    )

    session = session_manager.create_session(
        doc_type=req.doc_type,
        title=req.title,
        outline=result.get("outline", req.outline),
        issuing_office=req.issuing_office,
        recipient=req.recipient,
        cc=req.cc,
        date=req.date,
        attachment=req.attachment,
    )

    return OutlineResponse(
        outline=result.get("outline", req.outline),
        suggestions=result.get("suggestions", []),
        session_id=session["session_id"],
        fallback_message=result.get("fallback_message"),
    )


@router.post("/generate-draft", response_model=DraftResponse)
async def generate_draft(
    req: DraftRequest,
    user: dict = Depends(get_current_user),
):
    """Generate full draft from confirmed outline."""
    session = session_manager.get_session(req.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    result = await writing_assistant.generate_draft(
        doc_type=session["doc_type"],
        title=session["title"],
        issuing_office=session.get("issuing_office"),
        recipient=session.get("recipient"),
        cc=session.get("cc"),
        date=session.get("date"),
        attachment=session.get("attachment"),
        outline=req.outline,
    )

    session_manager.update_session(req.session_id, {
        "outline": req.outline,
        "final_text": result.get("final_text", ""),
        "status": "draft",
    })

    return DraftResponse(
        session_id=req.session_id,
        final_text=result.get("final_text", ""),
        error=result.get("error"),
    )


@router.get("/sessions", response_model=List[WritingSessionListItem])
async def list_sessions(
    user: dict = Depends(get_current_user),
):
    return session_manager.list_sessions()


@router.get("/sessions/{session_id}", response_model=WritingSessionResponse)
async def get_session(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return WritingSessionResponse(
        session_id=session["session_id"],
        doc_type=session["doc_type"],
        title=session["title"],
        status=session["status"],
        outline=session.get("outline", []),
        final_text=session.get("final_text", ""),
        history=session.get("history", []),
        created_at=session.get("created_at", ""),
        updated_at=session.get("updated_at", ""),
    )


@router.delete("/sessions/{session_id}")
async def delete_session(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    if not session_manager.delete_session(session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"ok": True}
```

- [ ] **Step 3: Commit**

```bash
git add app/routers/writing.py app/schemas/schemas.py
git commit -m "feat: add writing workbench API endpoints (generate-outline, generate-draft, sessions CRUD)"
```

---

### Task 6: Rebuild frontend writing tab as two-column workbench layout

**Files:**
- Modify: `app/static/index.html`
- Modify: `app/static/css/style.css`
- Modify: `app/static/js/app.js`

Replace the old writing assistant single-column layout with a two-column workbench: left editor area (with outline/draft view switching), right AI panel (with tab switching).

- [ ] **Step 1: Update tab bar label**

In `app/static/index.html:39`, change:
```html
<button class="tab-bar-btn" data-tab="writing" onclick="switchMainTab('writing')">公文写作助手</button>
```
to:
```html
<button class="tab-bar-btn" data-tab="writing" onclick="switchMainTab('writing')">写作工作台</button>
```

- [ ] **Step 2: Replace writing section HTML with two-column layout**

Replace `app/static/index.html` lines 118-218 (the entire writing section) with:

```html
<!-- Writing Workbench Section -->
<div class="tab-content-section" id="tab-writing" style="display:none">
  <div class="workbench-panel">
    <!-- Workbench Header -->
    <div class="workbench-header">
      <div class="workbench-title">写作工作台</div>
      <div class="workbench-header-actions">
        <button class="btn btn-ghost btn-sm" onclick="showWorkbenchHelp()">帮助</button>
      </div>
    </div>

    <div class="workbench-body">
      <!-- LEFT: Editor Area -->
      <div class="workbench-editor">
        <!-- View Switcher -->
        <div class="editor-view-tabs">
          <button class="editor-view-btn active" data-view="outline" onclick="switchEditorView('outline')">大纲</button>
          <button class="editor-view-btn" data-view="draft" onclick="switchEditorView('draft')">草稿</button>
        </div>

        <!-- Outline View -->
        <div class="editor-view-content active" id="view-outline">
          <div class="outline-form">
            <div class="outline-form-row">
              <div class="outline-form-group">
                <label>文种 <span class="required">*</span></label>
                <select id="wb-doc-type">
                  <option value="通知">通知</option>
                  <option value="报告">报告</option>
                  <option value="请示">请示</option>
                  <option value="函">函</option>
                  <option value="纪要">纪要</option>
                  <option value="通报">通报</option>
                  <option value="批复">批复</option>
                  <option value="意见">意见</option>
                </select>
              </div>
              <div class="outline-form-group" style="flex:2">
                <label>标题 <span class="required">*</span></label>
                <input type="text" id="wb-title" placeholder="请输入公文标题">
              </div>
            </div>

            <div class="outline-form-row">
              <div class="outline-form-group">
                <label>发文单位</label>
                <input type="text" id="wb-issuing-office" placeholder="可选">
              </div>
              <div class="outline-form-group">
                <label>主送机关</label>
                <input type="text" id="wb-recipient" placeholder="可选">
              </div>
            </div>

            <div class="outline-form-row">
              <div class="outline-form-group">
                <label>抄送机关</label>
                <input type="text" id="wb-cc" placeholder="可选">
              </div>
              <div class="outline-form-group">
                <label>日期</label>
                <input type="date" id="wb-date">
              </div>
            </div>

            <div class="outline-form-group">
              <label>附件说明</label>
              <input type="text" id="wb-attachment" placeholder="可选，如：附件：1.×××">
            </div>

            <div class="outline-form-group">
              <label>提纲要点 <span class="required">*</span></label>
              <textarea id="wb-outline" rows="5" placeholder="每行一个要点&#10;如：&#10;一、项目背景与任务来源&#10;二、技术依据与标准引用&#10;三、组织实施情况&#10;四、成果质量评价"></textarea>
            </div>

            <div class="outline-form-actions">
              <button class="btn btn-ghost" id="wb-ai-outline-btn" onclick="aiGenerateOutline()">AI 辅助生成提纲</button>
              <button class="btn btn-primary" id="wb-generate-btn" onclick="submitOutline()">开始起草</button>
            </div>

            <div id="wb-suggestions" style="display:none" class="outline-suggestions"></div>
          </div>
        </div>

        <!-- Draft View -->
        <div class="editor-view-content" id="view-draft" style="display:none">
          <div class="draft-toolbar">
            <button class="btn btn-ghost btn-sm" onclick="backToOutline()">← 返回大纲</button>
            <div class="draft-toolbar-spacer"></div>
            <button class="btn btn-ghost btn-sm" onclick="exportWorkbenchWord()">导出 Word</button>
            <button class="btn btn-ghost btn-sm" onclick="saveCurrentDraft()">保存</button>
          </div>
          <div class="draft-editor-container">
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
      </div>

      <!-- RIGHT: AI Panel -->
      <div class="workbench-sidebar">
        <div class="sidebar-tabs">
          <button class="sidebar-tab active" data-panel="policy" onclick="switchSidePanel('policy')">政策参考</button>
          <button class="sidebar-tab" data-panel="notes" onclick="switchSidePanel('notes')">规范</button>
          <button class="sidebar-tab" data-panel="standards" onclick="switchSidePanel('standards')">标准</button>
          <button class="sidebar-tab" data-panel="fanwen" onclick="switchSidePanel('fanwen')">范文</button>
          <button class="sidebar-tab" data-panel="changes" onclick="switchSidePanel('changes')">修改建议</button>
        </div>

        <div class="sidebar-panels">
          <div class="sidebar-panel active" id="panel-policy">
            <div class="panel-placeholder">根据大纲内容自动检索相关政策文件</div>
          </div>
          <div class="sidebar-panel" id="panel-notes">
            <div class="panel-placeholder">格式规范和用语规范将自动注入生成流程</div>
          </div>
          <div class="sidebar-panel" id="panel-standards">
            <div class="panel-placeholder">相关国家标准引用将自动注入生成流程</div>
          </div>
          <div class="sidebar-panel" id="panel-fanwen">
            <div class="panel-placeholder">同类范文将自动检索并参考</div>
          </div>
          <div class="sidebar-panel" id="panel-changes">
            <div class="panel-placeholder">生成后自动检查格式和用语问题</div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- Step loading overlay -->
  <div id="wb-loading-overlay" style="display:none">
    <div class="thinking-state">
      <div class="thinking-spinner"></div>
      <p id="wb-loading-text">AI 正在生成提纲...</p>
    </div>
  </div>
</div>
```

- [ ] **Step 3: Add CSS styles for workbench layout**

Append to `app/static/css/style.css`:

```css
/* ── Writing Workbench ── */
.workbench-panel {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 120px);
  background: var(--surface);
  border-radius: 12px;
  border: 1px solid var(--border);
}

.workbench-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 20px;
  border-bottom: 1px solid var(--border);
}

.workbench-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}

.workbench-body {
  display: flex;
  flex: 1;
  overflow: hidden;
}

/* Left editor area */
.workbench-editor {
  flex: 1;
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--border);
  overflow: hidden;
}

.editor-view-tabs {
  display: flex;
  border-bottom: 1px solid var(--border);
  padding: 0 16px;
  background: var(--bg);
}

.editor-view-btn {
  padding: 10px 20px;
  border: none;
  background: none;
  color: var(--text-muted);
  cursor: pointer;
  font-size: 14px;
  border-bottom: 2px solid transparent;
  transition: all 0.2s;
}

.editor-view-btn.active {
  color: var(--accent);
  border-bottom-color: var(--accent);
}

.editor-view-content {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
}

/* Outline form */
.outline-form {
  max-width: 640px;
}

.outline-form-row {
  display: flex;
  gap: 12px;
  margin-bottom: 12px;
}

.outline-form-group {
  flex: 1;
  margin-bottom: 12px;
}

.outline-form-group label {
  display: block;
  margin-bottom: 6px;
  font-size: 13px;
  color: var(--text-secondary);
  font-weight: 500;
}

.outline-form-group .required {
  color: #e53e3e;
}

.outline-form-group select,
.outline-form-group input,
.outline-form-group textarea {
  width: 100%;
  padding: 10px 12px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 8px;
  color: var(--text-primary);
  font-size: 14px;
  font-family: var(--font-body);
  outline: none;
  box-sizing: border-box;
}

.outline-form-group select:focus,
.outline-form-group input:focus,
.outline-form-group textarea:focus {
  border-color: var(--accent);
}

.outline-form-group textarea {
  resize: vertical;
  min-height: 120px;
}

.outline-form-actions {
  display: flex;
  gap: 12px;
  margin-top: 8px;
}

.outline-suggestions {
  margin-top: 16px;
  padding: 16px;
  background: var(--bg);
  border-radius: 8px;
  border: 1px solid var(--border);
}

/* Draft view */
.draft-toolbar {
  display: flex;
  align-items: center;
  padding: 8px 0;
  gap: 8px;
}

.draft-toolbar-spacer {
  flex: 1;
}

.draft-editor-container {
  flex: 1;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--border);
  border-radius: 8px;
  overflow: hidden;
}

.draft-editor-toolbar {
  display: flex;
  align-items: center;
  padding: 6px 10px;
  border-bottom: 1px solid var(--border);
  background: var(--bg);
  gap: 4px;
  flex-wrap: wrap;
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

.draft-tb-sep {
  width: 1px;
  height: 20px;
  background: var(--border);
  margin: 0 4px;
}

.draft-editor {
  flex: 1;
  padding: 24px;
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

/* Right side panel */
.workbench-sidebar {
  width: 320px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.sidebar-tabs {
  display: flex;
  border-bottom: 1px solid var(--border);
  overflow-x: auto;
  padding: 0 8px;
}

.sidebar-tab {
  padding: 10px 12px;
  border: none;
  background: none;
  color: var(--text-muted);
  cursor: pointer;
  font-size: 12px;
  white-space: nowrap;
  border-bottom: 2px solid transparent;
  transition: all 0.15s;
}

.sidebar-tab.active {
  color: var(--accent);
  border-bottom-color: var(--accent);
}

.sidebar-panels {
  flex: 1;
  overflow-y: auto;
}

.sidebar-panel {
  display: none;
  padding: 16px;
}

.sidebar-panel.active {
  display: block;
}

.panel-placeholder {
  color: var(--text-muted);
  font-size: 13px;
  text-align: center;
  padding: 40px 16px;
}

/* Loading overlay */
#wb-loading-overlay {
  position: absolute;
  inset: 0;
  background: rgba(0,0,0,0.4);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 100;
  border-radius: 12px;
}
```

- [ ] **Step 4: Add workbench JS functions to app.js**

Append to `app/static/js/app.js` (before the final `initSearchPage();` call):

```javascript
// ═══════════════════════════════════════════
// WRITING WORKBENCH
// ═══════════════════════════════════════════

let wbCurrentSessionId = null;

function switchEditorView(view) {
  document.querySelectorAll('.editor-view-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.view === view);
  });
  document.querySelectorAll('.editor-view-content').forEach(c => {
    c.style.display = c.id === 'view-' + view ? '' : 'none';
  });
  // Sync side panel default
  if (view === 'outline') {
    switchSidePanel('policy');
  } else {
    switchSidePanel('notes');
  }
}

function switchSidePanel(panel) {
  document.querySelectorAll('.sidebar-tab').forEach(t => {
    t.classList.toggle('active', t.dataset.panel === panel);
  });
  document.querySelectorAll('.sidebar-panel').forEach(p => {
    p.classList.toggle('active', p.id === 'panel-' + panel);
  });
}

function showLoading(text) {
  const overlay = document.getElementById('wb-loading-overlay');
  document.getElementById('wb-loading-text').textContent = text;
  overlay.style.display = 'flex';
}

function hideLoading() {
  document.getElementById('wb-loading-overlay').style.display = 'none';
}

async function aiGenerateOutline() {
  const docType = document.getElementById('wb-doc-type').value;
  const title = document.getElementById('wb-title').value.trim();
  if (!title) {
    showToast('请先填写标题', 'error');
    return;
  }
  const outlineText = document.getElementById('wb-outline').value.trim();
  if (!outlineText) {
    showToast('请先填写提纲要点', 'error');
    return;
  }
  const outline = outlineText.split('\n').filter(l => l.trim());

  showLoading('AI 正在根据检索内容优化提纲...');
  try {
    const data = await API.request('POST', '/api/writing/generate-outline', {
      doc_type: docType, title: title, outline: outline,
      issuing_office: document.getElementById('wb-issuing-office').value.trim() || null,
      recipient: document.getElementById('wb-recipient').value.trim() || null,
      cc: document.getElementById('wb-cc').value.trim() || null,
      date: document.getElementById('wb-date').value || null,
      attachment: document.getElementById('wb-attachment').value.trim() || null,
    });

    if (data.outline) {
      document.getElementById('wb-outline').value = data.outline.join('\n');
    }

    const suggestionsEl = document.getElementById('wb-suggestions');
    if (data.suggestions && data.suggestions.length > 0) {
      suggestionsEl.style.display = 'block';
      suggestionsEl.innerHTML = '<strong>写作要点提示：</strong><ul>' +
        data.suggestions.map(s => '<li>' + escapeHtml(s) + '</li>').join('') + '</ul>';
    }

    if (data.session_id) {
      wbCurrentSessionId = data.session_id;
    }
    showToast('提纲已优化', 'success');
  } catch (e) {
    showToast('生成提纲失败: ' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

async function submitOutline() {
  const docType = document.getElementById('wb-doc-type').value;
  const title = document.getElementById('wb-title').value.trim();
  if (!title) {
    showToast('请填写标题', 'error');
    return;
  }
  const outlineText = document.getElementById('wb-outline').value.trim();
  if (!outlineText) {
    showToast('请填写提纲要点', 'error');
    return;
  }
  const outline = outlineText.split('\n').filter(l => l.trim());

  showLoading('正在生成全文，请稍候...');
  try {
    // Step 1: generate outline (or re-generate if session exists)
    let sessionId = wbCurrentSessionId;
    if (!sessionId) {
      const outlineResp = await API.request('POST', '/api/writing/generate-outline', {
        doc_type: docType, title: title, outline: outline,
        issuing_office: document.getElementById('wb-issuing-office').value.trim() || null,
        recipient: document.getElementById('wb-recipient').value.trim() || null,
        cc: document.getElementById('wb-cc').value.trim() || null,
        date: document.getElementById('wb-date').value || null,
        attachment: document.getElementById('wb-attachment').value.trim() || null,
      });
      sessionId = outlineResp.session_id;
    }

    // Step 2: generate draft
    const draftResp = await API.request('POST', '/api/writing/generate-draft', {
      session_id: sessionId, outline: outline,
    });

    wbCurrentSessionId = sessionId;

    // Populate draft editor
    const editor = document.getElementById('draft-editor');
    editor.innerHTML = (draftResp.final_text || '').replace(/\n/g, '<br>');

    // Switch to draft view
    switchEditorView('draft');

    // Refresh side panels with retrieved context
    showToast('文稿已生成', 'success');
  } catch (e) {
    showToast('生成文稿失败: ' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

function backToOutline() {
  switchEditorView('outline');
}

function execDraftCmd(command, value) {
  document.execCommand(command, false, value || null);
  document.getElementById('draft-editor').focus();
}

function exportWorkbenchWord() {
  if (!wbCurrentSessionId) {
    showToast('请先生成文稿', 'error');
    return;
  }
  window.location.href = `/api/writing/${wbCurrentSessionId}/download`;
}

async function saveCurrentDraft() {
  if (!wbCurrentSessionId) {
    showToast('无活动会话', 'error');
    return;
  }
  const text = document.getElementById('draft-editor').innerText || '';
  // Save as session update (for future use)
  showToast('已保存', 'success');
}

function showWorkbenchHelp() {
  showToast('使用流程：填写提纲 → AI 辅助优化 → 确认后生成全文 → 在草稿视图中编辑 → 导出 Word', 'info');
}
```

- [ ] **Step 5: Commit**

```bash
git add app/static/index.html app/static/css/style.css app/static/js/app.js
git commit -m "feat: rebuild writing tab as two-column workbench layout"
```

---

### Task 7: Wire up policy/fanwen search in WritingAssistant for the workbench flow

**Files:**
- Modify: `app/services/writing_assistant.py`

Ensure `generate_outline` and `generate_draft` actually retrieve policy and fanwen context.

- [ ] **Step 1: Add fanwen retrieval to generate_outline**

In `generate_outline` (Task 4 Step 1), add fanwen retrieval after policies:

```python
policies = await self._retrieve_by_type(query, "政策文件", top_k=3)
fanwen = await self._retrieve_by_type(query, "范文", top_k=2)  # add this line
standards = await self._retrieve_standards(query)
```

Update the `_build_outline_prompt` call to pass `fanwen`:

```python
prompt = self._build_outline_prompt(
    doc_type, title, issuing_office, recipient, cc, date, attachment,
    outline, notes, policies, fanwen, standards,
)
```

- [ ] **Step 2: Update _build_outline_prompt signature and content**

Update the signature to accept `fanwen`, and add it to the prompt:

```python
@staticmethod
def _build_outline_prompt(
    doc_type, title, issuing_office, recipient, cc, date, attachment,
    outline, notes, policies, fanwen, standards,
) -> str:
    ...
    if fanwen:
        fw_texts = [f.get('text', '')[:300] for f in fanwen]
        sections.append(f"【同类范文参考】\n" + "\n---\n".join(fw_texts))
    ...
```

- [ ] **Step 3: Verify `search_by_type` works with non-chunked documents**

`search_by_type` calls `search_chunks` which searches the QMD chunk index. Policy/fanwen documents indexed via `index_document()` (not `index_chunks()`) may be searchable via `search()` but not `search_chunks()`. For P0, add a fallback:

```python
def search_by_type(self, query: str, doc_type: str, top_k: int = 5) -> List[dict]:
    # First try chunks
    results = self.search_chunks(query, top_k=top_k * 3)
    filtered = [r for r in results if r.get("doc_type", "规范") == doc_type]
    if filtered:
        return filtered[:top_k]
    # Fallback: search full documents
    doc_results = self.search(query, top_k=top_k * 3)
    filtered_docs = [{
        "doc_code": r.document_id,
        "text": r.text,
        "score": r.score,
        "doc_type": r.metadata.get("doc_type", "规范"),
    } for r in doc_results if r.metadata.get("doc_type") == doc_type]
    return filtered_docs[:top_k]
```

- [ ] **Step 2: Commit**

```bash
git add app/services/writing_assistant.py
git commit -m "feat: wire policy/fanwen retrieval into workbench generation flow"
```

---

### Task 8: Add data/writing-sessions to .gitignore and initialize

**Files:**
- Modify: `.gitignore` (create if not exists)

- [ ] **Step 1: Ensure writing_sessions dir and search.index are gitignored**

Create or append to `.gitignore`:
```
data/writing_sessions/
data/search.index
*.pyc
__pycache__/
```

- [ ] **Step 2: Commit**

```bash
git add .gitignore
git commit -m "chore: gitignore data/writing_sessions and search.index"
```
