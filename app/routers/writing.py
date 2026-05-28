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
    ChangeItem, DraftRequest, DraftResponse, OutlineRequest, OutlineResponse,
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
