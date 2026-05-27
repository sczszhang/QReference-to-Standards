import json
import tempfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.routers.dependencies import get_current_user
from app.schemas.schemas import (
    ChangeItem, StandardRef, WritingOptions, WritingRequest, WritingResponse,
)
from app.services.pdf_text_extractor import extract_text_from_pdf
from app.services.word_exporter import export_document
from app.services.writing_assistant import WritingAssistant

router = APIRouter(prefix="/api/writing", tags=["writing"])
writing_assistant = WritingAssistant()


@router.post("/assist", response_model=WritingResponse)
async def writing_assist(
    doc_type: str = Form(...),
    input_method: str = Form(..., pattern=r"^(paste|upload)$"),
    input_text: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    options: str = Form('{"check_format":true,"check_language":true,"check_errors":true}'),
    user: dict = Depends(get_current_user),
):
    """Process a document writing assistance request."""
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
        if not file.filename or not file.filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=422, detail="Only PDF files are supported")

        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(await file.read())

        try:
            content = extract_text_from_pdf(tmp_path)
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
        revised_text=session["revised_text"],
        input_method=session["input_method"],
        changes=session["changes"],
        doc_type=session["doc_type"],
    )

    return FileResponse(
        path=str(output_path),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=f"{session['doc_type']}_修改稿.docx",
    )
