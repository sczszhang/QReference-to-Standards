import json
import logging
import tempfile
from pathlib import Path
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from starlette.background import BackgroundTask
from fastapi.responses import FileResponse, Response, StreamingResponse

from app.routers.dependencies import get_current_user
from app.schemas.schemas import (
    ChangeItem, ChatRequest, ChatResponse, CollectedInfo,
    DraftRequest, DraftResponse,
    PolishRequest, PolishResponse, StylePresetInfo,
    WritingSessionResponse,
)
from app.services.llm_service import generate_stream
from app.services.word_exporter import export_document
from app.services.writing_assistant import WritingAssistant
from app.services.writing_session_manager import WritingSessionManager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/writing", tags=["writing"])
writing_assistant = WritingAssistant()
session_manager = WritingSessionManager()


@router.post("/generate-draft-stream")
async def generate_draft_stream(
    req: DraftRequest,
    user: dict = Depends(get_current_user),
):
    """Stream draft generation using SSE."""
    session = session_manager.get_session(req.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    wc = req.word_count or session.get("word_count", 1500)
    sp = req.style_preset or session.get("style_preset", "")
    prompt = writing_assistant.build_full_draft_prompt(
        doc_type=session.get("doc_type", ""),
        title=session.get("title", ""),
        issuing_office=session.get("issuing_office"),
        recipient=session.get("recipient"),
        cc=session.get("cc"),
        date=session.get("date"),
        attachment=session.get("attachment"),
        outline=req.outline,
        word_count=wc,
        style_preset=sp or None,
    )

    async def event_generator():
        full_text = ""
        async for chunk in generate_stream(prompt, "你是一个党政机关公文写作专家。"):
            full_text += chunk
            yield f"data: {json.dumps({'chunk': chunk, 'done': False})}\n\n"

        session_manager.update_session(req.session_id, {
            "outline": req.outline,
            "final_text": full_text,
            "status": "draft",
        })
        yield f"data: {json.dumps({'chunk': '', 'done': True})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.get("/style-presets", response_model=List[StylePresetInfo])
async def list_style_presets(
    user: dict = Depends(get_current_user),
):
    """List available writing style presets."""
    from app.services.prompts.style_presets import get_preset_info
    return [StylePresetInfo(**p) for p in get_preset_info()]


@router.get("/{session_id}/download-md")
async def download_markdown(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    """Download a session document as Markdown."""
    session = session_manager.get_session(session_id)
    if not session:
        session = writing_assistant.load_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    text = session.get("final_text", session.get("revised_text", ""))
    if not text:
        raise HTTPException(status_code=404, detail="没有可导出的内容")

    # Strip HTML tags if present (draft editor stores HTML)
    import re
    text = re.sub(r'<[^>]+>', '', text)
    # Convert <br> to newlines
    text = text.replace('<br>', '\n').replace('<br/>', '\n').replace('<br />', '\n')
    # Decode HTML entities
    text = text.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&nbsp;', ' ')

    title = session.get("title", session.get("doc_type", "文稿"))
    filename = f"{title}.md"

    return Response(
        content=text,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{session_id}/download")
async def download_document(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    """Download a session document as .docx. Tries workbench sessions first, then legacy."""
    session = session_manager.get_session(session_id)
    if not session:
        session = writing_assistant.load_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在或已过期")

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
        background=BackgroundTask(output_path.unlink, missing_ok=True),
    )


@router.post("/chat", response_model=ChatResponse)
async def chat(
    req: ChatRequest,
    user: dict = Depends(get_current_user),
):
    """Send a message in the writing chat. Creates a new session if no session_id."""
    if req.session_id:
        session = session_manager.get_session(req.session_id)
        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")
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


@router.get("/chat/{session_id}", response_model=WritingSessionResponse)
async def get_chat_session(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    """Get a chat session with full state."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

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


@router.post("/chat/{session_id}/confirm-outline", response_model=DraftResponse)
async def confirm_outline_and_generate(
    session_id: str,
    req: DraftRequest,
    user: dict = Depends(get_current_user),
):
    """Confirm outline and generate full draft."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    collected = session.get("collected_info", {})

    wc = req.word_count or int(collected.get("word_count", session.get("word_count", 1500)))
    sp = req.style_preset or session.get("style_preset", "")
    result = await writing_assistant.generate_draft(
        doc_type=collected.get("doc_type", session.get("doc_type", "")),
        title=collected.get("topic", session.get("title", "")),
        issuing_office=collected.get("issuing_office"),
        recipient=collected.get("recipient"),
        cc=collected.get("cc"),
        date=collected.get("date"),
        attachment=collected.get("attachment"),
        outline=req.outline,
        word_count=wc,
        style_preset=sp or None,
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


@router.post("/chat/{session_id}/polish", response_model=PolishResponse)
async def polish_draft_text(
    session_id: str,
    req: PolishRequest,
    user: dict = Depends(get_current_user),
):
    """Polish selected text or full draft."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    result = await writing_assistant.polish_text(req.text, req.scope)

    changes = []
    for c in result.get("changes", []):
        try:
            changes.append(ChangeItem(**c))
        except Exception:
            logger.warning("Skipping malformed change item: %s", c)

    return PolishResponse(
        polished_text=result["polished_text"],
        changes=changes,
    )
