import json
import logging
import tempfile
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from starlette.background import BackgroundTask
from fastapi.responses import FileResponse

from app.routers.dependencies import get_current_user
from app.schemas.schemas import (
    ChangeItem, ChatRequest, ChatResponse, CollectedInfo,
    DraftRequest, DraftResponse, OutlineRequest, OutlineResponse,
    PolishRequest, PolishResponse,
    StandardRef, WritingResponse,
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
    """List all writing sessions for the current user."""
    return session_manager.list_sessions()


@router.get("/sessions/{session_id}", response_model=WritingSessionResponse)
async def get_session(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    """Get a specific writing session by ID."""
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
    """Delete a writing session."""
    if not session_manager.delete_session(session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"ok": True}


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


@router.post("/chat/{session_id}/confirm-outline", response_model=DraftResponse)
async def confirm_outline_and_generate(
    session_id: str,
    req: DraftRequest,
    user: dict = Depends(get_current_user),
):
    """Confirm outline and generate full draft."""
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
