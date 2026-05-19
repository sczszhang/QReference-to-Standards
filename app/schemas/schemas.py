from pydantic import BaseModel, Field
from typing import Optional, List


# ── Auth ──

class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=256)


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=100)
    password: str = Field(..., min_length=6, max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: str


# ── Search ──

class SearchRequest(BaseModel):
    query: str = Field(..., min_length=0, max_length=500)
    top_k: int = Field(default=10, ge=1, le=100)
    doc_id: Optional[int] = None


class DocumentInfo(BaseModel):
    title: str
    code: Optional[str] = None


# ── Figures ──

class FigureResponse(BaseModel):
    id: int
    doc_id: int
    page_number: int
    caption: Optional[str] = None
    figure_type: str


class HighlightInfo(BaseModel):
    snippet: Optional[str] = None
    standard_number: Optional[str] = None
    clause_number: Optional[str] = None


class SearchResultItem(BaseModel):
    clause_id: int
    doc_id: Optional[int] = None
    clause_number: Optional[str] = None
    content: str
    page_number: Optional[int] = None
    document: DocumentInfo
    score: float
    figures: List[FigureResponse] = []
    highlight: Optional[HighlightInfo] = None


class SearchResponse(BaseModel):
    query: str
    results: List[SearchResultItem]
    total: int


# ── AI summary ──

class AskRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    clause_ids: List[int] = Field(default_factory=list)
    use_rag: bool = False
    doc_id: Optional[int] = None
    context_chunks: int = Field(default=5, ge=1, le=20)


class SourceInfo(BaseModel):
    doc_code: str
    clause_number: str = ""
    content: str = ""
    score: float = 0.0


class AskResponse(BaseModel):
    question: str
    answer: str
    sources: List[SourceInfo] = []
    referenced_assets: List[str] = []


# ── Document management ──

class DocumentResponse(BaseModel):
    id: int
    title: str
    code: Optional[str] = None
    description: Optional[str] = None
    filename: Optional[str] = None
    page_count: int
    pages_total: int = 0
    pages_processed: int = 0
    status: str
    created_at: str
    content_md: Optional[str] = None
    md_status: Optional[str] = None
    pages_md: Optional[str] = None        # JSON array of per-page markdown
    pages_reviewed: int = 0


class DocumentListResponse(BaseModel):
    documents: List[DocumentResponse]
    total: int


# ── User management ──

class UserResponse(BaseModel):
    id: int
    username: str
    role: str
    created_at: str


class UserListResponse(BaseModel):
    users: List[UserResponse]
    total: int


class UserRoleUpdate(BaseModel):
    role: str = Field(..., pattern=r"^(admin|user)$")


# ── Feedback ──

class FeedbackSubmit(BaseModel):
    clause_id: int
    doc_id: int
    page_number: Optional[int] = None
    bboxes: Optional[list] = None
    description: str = Field(..., min_length=1, max_length=2000)
    correction: Optional[str] = Field(None, max_length=2000)


class FeedbackResponse(BaseModel):
    id: int
    clause_id: int
    doc_id: int
    page_number: Optional[int] = None
    bbox_json: Optional[str] = None
    description: str
    correction: Optional[str] = None
    status: str
    username: str
    clause_content: Optional[str] = None
    created_at: str


class FeedbackListResponse(BaseModel):
    feedbacks: List[FeedbackResponse]
    total: int


class FeedbackUpdate(BaseModel):
    status: Optional[str] = Field(None, pattern=r"^(confirmed|completed|rejected)$")
    corrected_content: Optional[str] = Field(None, min_length=1)
    admin_note: Optional[str] = None


class ClauseUpdateRequest(BaseModel):
    clause_number: str | None = None
    clause_title: str | None = None
    content: str | None = None
    clause_type: str | None = None
    page_number: int | None = None
    keywords: str | None = None
    chapter_title: str | None = None
    is_corrected: bool | None = None


class MdUpdateRequest(BaseModel):
    content_md: str


class ReviewStateUpdate(BaseModel):
    review_state: str  # JSON string — 审核进度状态


class PagesMdRequest(BaseModel):
    pages_md: str  # JSON array of per-page markdown strings
