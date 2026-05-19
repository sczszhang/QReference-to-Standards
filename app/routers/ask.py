from fastapi import APIRouter, Depends
from app.routers.dependencies import get_current_user
from app.schemas.schemas import AskRequest, AskResponse
from app.services.rag_engine import RagEngine

router = APIRouter(prefix="/api/ask", tags=["ask"])
rag_engine = RagEngine()


@router.post("", response_model=AskResponse)
def ask(req: AskRequest, user: dict = Depends(get_current_user)):
    result = rag_engine.ask(req.query, context_chunks=req.context_chunks or 5)
    return AskResponse(
        question=result["question"],
        answer=result["answer"],
        sources=result["sources"],
        referenced_assets=result["referenced_assets"],
    )
