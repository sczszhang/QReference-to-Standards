import json
import logging
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import List

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import text

from app import config
from app.database import get_connection, company_info, companies
from app.routers.dependencies import get_current_user
from app.schemas.schemas import (
    BidAnalysisResponse,
    BidOutlineRequest,
    BidOutlineResponse,
    BidChapterRequest,
    BidGenerateAllRequest,
    CompanyCreate,
    CompanyUpdate,
    CompanyResponse,
    CompanyListResponse,
    CompanyInfoCreate,
    CompanyInfoUpdate,
    CompanyInfoResponse,
    CompanyInfoListResponse,
)
from app.services.bid_service import (
    analyze_bid_document,
    generate_outline,
    generate_chapter_stream,
    generate_all_chapters,
    get_company_info,
    strip_meta_commentary,
    _flatten_leaf_nodes,
)
from app.services.bid_session_manager import BidSessionManager
from app.services.pdf_text_extractor import extract_text

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/bid", tags=["bid"])
session_manager = BidSessionManager()

COMPANY_DOCS_DIR = config.DATA_DIR / "company_docs"
COMPANY_DOCS_DIR.mkdir(parents=True, exist_ok=True)


# ── Bid Generation Endpoints ──


@router.post("/analyze", response_model=BidAnalysisResponse)
async def analyze_tender(
    files: list[UploadFile] = File(...),
    user: dict = Depends(get_current_user),
):
    """Upload tender document and optional reference bid docs for analysis.
    First file is the tender, rest are historical reference bids."""
    if not files:
        raise HTTPException(status_code=400, detail="请至少上传招标文件")

    MAX_FILE_SIZE = 50 * 1024 * 1024      # 50MB
    MAX_TOTAL_SIZE = 200 * 1024 * 1024    # 200MB
    ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc", ".txt"}

    total_size = 0
    for f in files:
        content = await f.read()
        total_size += len(content)
        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"{f.filename} 超过单文件 50MB 限制"
            )
        ext = Path(f.filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"{f.filename} 格式不支持，请上传 PDF 或 Word 文档"
            )
        await f.seek(0)

    if total_size > MAX_TOTAL_SIZE:
        raise HTTPException(status_code=413, detail="总文件大小超过 200MB 限制")

    # ── Process tender (first file) ──
    tender_file = files[0]
    tender_path = config.UPLOAD_DIR / f"bid_{uuid.uuid4().hex}_{tender_file.filename}"
    tender_path.parent.mkdir(parents=True, exist_ok=True)
    content = await tender_file.read()
    tender_path.write_bytes(content)

    try:
        tender_text = extract_text(tender_path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"招标文件解析失败: {e}")
    finally:
        tender_path.unlink(missing_ok=True)

    # ── Process reference files (rest) ──
    reference_texts = []
    for ref_file in files[1:]:
        ref_path = config.UPLOAD_DIR / f"ref_{uuid.uuid4().hex}_{ref_file.filename}"
        ref_content = await ref_file.read()
        ref_path.write_bytes(ref_content)
        try:
            ref_text = extract_text(ref_path)
            reference_texts.append(ref_text)
        except Exception as e:
            logger.warning("Failed to extract reference doc %s: %s", ref_file.filename, e)
        finally:
            ref_path.unlink(missing_ok=True)

    reference_text = "\n\n---\n\n".join(reference_texts) if reference_texts else ""

    # LLM analysis
    analysis = await analyze_bid_document(tender_text, reference_text)

    # Create session
    session = session_manager.create_session(
        project_name=analysis.get("project_name", ""),
        tender_text=tender_text,
        reference_text=reference_text,
        analysis=analysis,
    )

    return BidAnalysisResponse(
        session_id=session["session_id"],
        project_name=analysis.get("project_name", ""),
        budget=analysis.get("budget", ""),
        duration=analysis.get("duration", ""),
        qualification_requirements=analysis.get("qualification_requirements", []),
        scoring_criteria=[{"id": r["id"], "text": r["text"]} for r in analysis.get("scoring_criteria", [])],
        technical_requirements=[{"id": r["id"], "text": r["text"]} for r in analysis.get("technical_requirements", [])],
        submission_requirements=analysis.get("submission_requirements", []),
        raw_text=tender_text[:2000],
        reference_summary=analysis.get("reference_summary", ""),
    )


@router.post("/generate-outline", response_model=BidOutlineResponse)
async def generate_bid_outline(
    req: BidOutlineRequest,
    user: dict = Depends(get_current_user),
):
    """Generate bid outline based on analysis results."""
    session = session_manager.get_session(req.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    analysis = session.get("analysis", {})
    result = await generate_outline(analysis)

    # Save outline to session
    session_manager.update_session(req.session_id, {
        "outline": result["outline"],
        "status": "outline",
    })

    return BidOutlineResponse(outline=result["outline"])


@router.post("/generate-chapter")
async def generate_bid_chapter(
    req: BidChapterRequest,
    user: dict = Depends(get_current_user),
):
    """Stream-generate a single bid chapter via SSE."""
    session = session_manager.get_session(req.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    company_info_dict = get_company_info(company_id=req.company_id) if req.company_id else {}
    outline = session.get("outline", [])
    analysis = session.get("analysis", {})
    previous_chapters = session.get("chapters", [])
    reference_text = session.get("reference_text", "")

    async def event_generator():
        full_content = ""
        async for chunk in generate_chapter_stream(
            chapter_title=req.chapter_title,
            chapter_index=req.chapter_index,
            total_chapters=req.total_chapters,
            analysis=analysis,
            company_info_dict=company_info_dict,
            outline=outline,
            previous_chapters=previous_chapters,
            reference_text=reference_text,
        ):
            yield chunk
            try:
                data = json.loads(chunk[6:] if chunk.startswith("data: ") else chunk)
                if "chunk" in data and data["chunk"]:
                    full_content += data["chunk"]
            except (json.JSONDecodeError, IndexError):
                pass

        # Clean up and save
        cleaned = strip_meta_commentary(full_content)
        session_manager.add_chapter(req.session_id, req.chapter_title, cleaned)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.post("/generate-all")
async def generate_all_chapters_endpoint(
    req: BidGenerateAllRequest,
    user: dict = Depends(get_current_user),
):
    """Generate all chapters concurrently via SSE."""
    session = session_manager.get_session(req.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    company_info_dict = get_company_info(company_id=req.company_id) if req.company_id else {}
    outline = session.get("outline", [])
    analysis = session.get("analysis", {})
    reference_text = session.get("reference_text", "")

    async def event_generator():
        full_content_by_id = {}

        async for event in generate_all_chapters(
            outline=outline,
            analysis=analysis,
            company_info_dict=company_info_dict,
            reference_text=reference_text,
        ):
            yield event
            # Track content for saving
            try:
                data = json.loads(event[6:] if event.startswith("data: ") else event)
                if data.get("all_done"):
                    # Save all chapters
                    leaves = _flatten_leaf_nodes(outline)
                    for leaf in leaves:
                        content = full_content_by_id.get(leaf["id"], "")
                        if content:
                            cleaned = strip_meta_commentary(content)
                            session_manager.add_chapter(req.session_id, leaf["full_title"], cleaned)
                elif data.get("node_id") and data.get("chunk"):
                    full_content_by_id.setdefault(data["node_id"], "")
                    full_content_by_id[data["node_id"]] += data["chunk"]
            except (json.JSONDecodeError, IndexError, KeyError):
                pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.get("/{session_id}/download")
async def download_bid(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    """Download the complete bid document as .docx."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    chapters = session.get("chapters", [])
    if not chapters:
        raise HTTPException(status_code=400, detail="尚无已生成的章节")

    from docx import Document
    from docx.shared import Pt, Cm, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    doc = Document()

    # Page setup (公文标准)
    section = doc.sections[0]
    section.top_margin = Cm(3.7)
    section.bottom_margin = Cm(3.5)
    section.left_margin = Cm(2.8)
    section.right_margin = Cm(2.6)

    style = doc.styles['Normal']
    font = style.font
    font.name = '仿宋'
    font.size = Pt(16)
    style.element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋')
    pf = style.paragraph_format
    pf.line_spacing = Pt(28)

    for ch in chapters:
        # Title
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(ch["title"])
        run.bold = True
        run.font.size = Pt(18)
        run.font.name = '黑体'
        run.element.rPr.rFonts.set(qn('w:eastAsia'), '黑体')
        p.paragraph_format.space_after = Pt(12)

        # Content
        content = ch.get("content", "")
        # Strip any markdown remnants
        content = re.sub(r'[#*`]', '', content)
        for line in content.strip().split('\n'):
            line = line.strip()
            if not line:
                continue
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            run = p.add_run(line)
            run.font.size = Pt(16)
            run.font.name = '仿宋'
            run.element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋')
            p.paragraph_format.first_line_indent = Pt(32)
            p.paragraph_format.line_spacing = Pt(28)

    import io
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)

    project_name = session.get("project_name", "标书")
    filename = f"{project_name}.docx"

    from fastapi.responses import Response
    return Response(
        content=buf.read(),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.get("/{session_id}/text")
async def get_bid_text(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    """Get the full bid document text for export."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    chapters = session.get("chapters", [])
    texts = []
    for ch in chapters:
        texts.append(f"# {ch['title']}\n\n{ch['content']}")

    return {"text": "\n\n".join(texts)}


class ChapterSyncItem(BaseModel):
    title: str
    content: str


@router.post("/{session_id}/sync-chapters")
async def sync_chapters(
    session_id: str,
    req: List[ChapterSyncItem],
    user: dict = Depends(get_current_user),
):
    """Sync edited chapter content from frontend to server session."""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    chapters = [{"title": item.title, "content": item.content} for item in req]
    session_manager.update_session(session_id, {"chapters": chapters})
    return {"detail": "已同步"}


# ── Companies CRUD Endpoints ──


@router.get("/companies", response_model=CompanyListResponse)
async def list_companies(user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        rows = conn.execute(companies.select().order_by(companies.c.name)).fetchall()
    finally:
        conn.close()
    items = [CompanyResponse(id=r.id, name=r.name, created_at=str(r.created_at or ""), updated_at=str(r.updated_at or "")) for r in rows]
    return CompanyListResponse(items=items, total=len(items))


@router.post("/companies", response_model=CompanyResponse)
async def create_company(req: CompanyCreate, user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        conn.execute(companies.insert().values(name=req.name))
        conn.commit()
        row = conn.execute(companies.select().order_by(companies.c.id.desc()).limit(1)).fetchone()
        return CompanyResponse(id=row.id, name=row.name, created_at=str(row.created_at or ""), updated_at=str(row.updated_at or ""))
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@router.put("/companies/{company_id}", response_model=CompanyResponse)
async def update_company(company_id: int, req: CompanyUpdate, user: dict = Depends(get_current_user)):
    if not req.name:
        raise HTTPException(status_code=400, detail="名称不能为空")
    conn = get_connection()
    try:
        result = conn.execute(companies.update().where(companies.c.id == company_id).values(name=req.name))
        conn.commit()
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="公司不存在")
        row = conn.execute(companies.select().where(companies.c.id == company_id)).fetchone()
        return CompanyResponse(id=row.id, name=row.name, created_at=str(row.created_at or ""), updated_at=str(row.updated_at or ""))
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@router.delete("/companies/{company_id}")
async def delete_company(company_id: int, user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        conn.execute(company_info.delete().where(company_info.c.company_id == company_id))
        result = conn.execute(companies.delete().where(companies.c.id == company_id))
        conn.commit()
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="公司不存在")
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()
    return {"detail": "已删除"}


# ── Company Info CRUD Endpoints ──


@router.get("/company-info", response_model=CompanyInfoListResponse)
async def list_company_info(
    category: str = None,
    company_id: int = None,
    user: dict = Depends(get_current_user),
):
    """List company info, optionally filtered by category and/or company."""
    conn = get_connection()
    try:
        query = company_info.select()
        conditions = []
        if category:
            conditions.append(company_info.c.category == category)
        if company_id:
            conditions.append(company_info.c.company_id == company_id)
        if conditions:
            query = query.where(*conditions)
        rows = conn.execute(query.order_by(company_info.c.category, company_info.c.sort_order)).fetchall()
    finally:
        conn.close()

    items = []
    for row in rows:
        items.append(CompanyInfoResponse(
            id=row.id,
            company_id=row.company_id,
            category=row.category,
            title=row.title,
            content=row.content or "{}",
            file_paths=row.file_paths or "{}",
            sort_order=row.sort_order or 0,
            created_at=str(row.created_at) if row.created_at else "",
            updated_at=str(row.updated_at) if row.updated_at else "",
        ))

    return CompanyInfoListResponse(items=items, total=len(items))


@router.post("/company-info", response_model=CompanyInfoResponse)
async def create_company_info(
    req: CompanyInfoCreate,
    user: dict = Depends(get_current_user),
):
    """Create a new company info entry."""
    conn = get_connection()
    try:
        conn.execute(company_info.insert().values(
            company_id=req.company_id,
            category=req.category,
            title=req.title,
            content=req.content,
            file_paths=req.file_paths,
            sort_order=req.sort_order,
        ))
        conn.commit()

        # Fetch the newly created row
        row = conn.execute(
            company_info.select().order_by(company_info.c.id.desc()).limit(1)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=500, detail="创建后无法读取")
        new_id = row.id
        created_at = str(row.created_at) if row.created_at else ""
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        logger.exception("Failed to create company info")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

    return CompanyInfoResponse(
        id=new_id,
        company_id=req.company_id,
        category=req.category,
        title=req.title,
        content=req.content,
        file_paths=req.file_paths,
        sort_order=req.sort_order,
        created_at=created_at,
        updated_at=created_at,
    )


@router.post("/company-info/reorder")
async def reorder_company_info(
    req: list[dict],
    user: dict = Depends(get_current_user),
):
    """Batch update sort_order for company info entries (drag-and-drop)."""
    conn = get_connection()
    try:
        for entry in req:
            item_id = entry.get("id")
            sort_order = entry.get("sort_order", 0)
            conn.execute(
                company_info.update()
                .where(company_info.c.id == item_id)
                .values(sort_order=sort_order)
            )
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("Failed to reorder company info")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()
    return {"detail": "排序已更新"}


@router.put("/company-info/{item_id}", response_model=CompanyInfoResponse)
async def update_company_info(
    item_id: int,
    req: CompanyInfoUpdate,
    user: dict = Depends(get_current_user),
):
    """Update a company info entry."""
    updates = req.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="没有要更新的字段")

    conn = get_connection()
    try:
        result = conn.execute(
            company_info.update()
            .where(company_info.c.id == item_id)
            .values(**updates)
        )
        conn.commit()
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="条目不存在")

        # Fetch updated row
        row = conn.execute(
            company_info.select().where(company_info.c.id == item_id)
        ).fetchone()
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        logger.exception("Failed to update company info")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

    return CompanyInfoResponse(
        id=row.id,
        company_id=row.company_id,
        category=row.category,
        title=row.title,
        content=row.content or "{}",
        file_paths=row.file_paths or "{}",
        sort_order=row.sort_order or 0,
        created_at=str(row.created_at) if row.created_at else "",
        updated_at=str(row.updated_at) if row.updated_at else "",
    )


@router.delete("/company-info/{item_id}")
async def delete_company_info(
    item_id: int,
    user: dict = Depends(get_current_user),
):
    """Delete a company info entry."""
    conn = get_connection()
    try:
        # Get file paths before deleting
        row = conn.execute(
            company_info.select().where(company_info.c.id == item_id)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="条目不存在")

        # Remove associated files
        if row.file_paths:
            existing = json.loads(row.file_paths)
            if isinstance(existing, dict):
                for fp in existing.values():
                    p = Path(fp)
                    if p.exists():
                        p.unlink(missing_ok=True)
            elif isinstance(existing, list):
                for fp in existing:
                    p = Path(fp)
                    if p.exists():
                        p.unlink(missing_ok=True)

        conn.execute(company_info.delete().where(company_info.c.id == item_id))
        conn.commit()
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        logger.exception("Failed to delete company info")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

    return {"detail": "已删除"}


@router.put("/company-info/reorder")
async def reorder_company_info_put(
    req: list[dict],
    user: dict = Depends(get_current_user),
):
    """Batch update sort_order for company info entries (drag-and-drop)."""
    conn = get_connection()
    try:
        for entry in req:
            item_id = entry.get("id")
            sort_order = entry.get("sort_order", 0)
            conn.execute(
                company_info.update()
                .where(company_info.c.id == item_id)
                .values(sort_order=sort_order)
            )
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.exception("Failed to reorder company info")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()
    return {"detail": "排序已更新"}


@router.post("/company-info/{item_id}/upload/{field_key}")
async def upload_company_doc(
    item_id: int,
    field_key: str,
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
):
    """Upload a scanned document for a specific field of a company info entry."""
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', field_key):
        raise HTTPException(status_code=400, detail="无效的字段名")

    conn = get_connection()
    try:
        row = conn.execute(
            company_info.select().where(company_info.c.id == item_id)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="条目不存在")

        company_id = row.company_id or 0
        ext = Path(file.filename).suffix if file.filename else ".pdf"
        dest_dir = COMPANY_DOCS_DIR / str(company_id) / str(item_id)
        dest_dir.mkdir(parents=True, exist_ok=True)

        existing = json.loads(row.file_paths) if row.file_paths else {}
        if isinstance(existing, list):
            existing = {}
        old_path = existing.get(field_key)
        if old_path:
            Path(old_path).unlink(missing_ok=True)

        filename = f"{field_key}{ext}"
        dest = dest_dir / filename
        content = await file.read()
        dest.write_bytes(content)

        existing[field_key] = str(dest)
        conn.execute(
            company_info.update().where(company_info.c.id == item_id).values(
                file_paths=json.dumps(existing, ensure_ascii=False)
            )
        )
        conn.commit()

        return {"detail": "上传成功", "field_key": field_key, "path": str(dest)}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@router.delete("/company-info/{item_id}/files/{field_key}")
async def delete_company_file(
    item_id: int,
    field_key: str,
    user: dict = Depends(get_current_user),
):
    """Delete a specific file by field key."""
    conn = get_connection()
    try:
        row = conn.execute(
            company_info.select().where(company_info.c.id == item_id)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="条目不存在")

        existing = json.loads(row.file_paths) if row.file_paths else {}
        if isinstance(existing, list):
            existing = {}
        old_path = existing.pop(field_key, None)
        if old_path:
            Path(old_path).unlink(missing_ok=True)

        conn.execute(
            company_info.update().where(company_info.c.id == item_id).values(
                file_paths=json.dumps(existing, ensure_ascii=False)
            )
        )
        conn.commit()
        return {"detail": "已删除"}
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@router.get("/company-info/{item_id}/files/{field_key}")
async def get_company_file(
    item_id: int,
    field_key: str,
    user: dict = Depends(get_current_user),
):
    """Serve a scanned document for preview/download."""
    conn = get_connection()
    try:
        row = conn.execute(
            company_info.select().where(company_info.c.id == item_id)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="条目不存在")
        file_paths = json.loads(row.file_paths) if row.file_paths else {}
        if isinstance(file_paths, list):
            file_paths = {}
        path = file_paths.get(field_key)
        if not path:
            raise HTTPException(status_code=404, detail="文件不存在或未上传")
        if not Path(path).exists():
            raise HTTPException(status_code=404, detail="文件已丢失")
    finally:
        conn.close()

    return FileResponse(path)
