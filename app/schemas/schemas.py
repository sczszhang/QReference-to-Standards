from pydantic import BaseModel, Field, model_validator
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
    doc_code: Optional[str] = None


class DocumentInfo(BaseModel):
    title: str
    code: Optional[str] = None


class AssetInfo(BaseModel):
    type: str
    local_id: str
    caption: Optional[str] = None
    content: Optional[str] = None


class SearchResultItem(BaseModel):
    doc_code: str
    doc_title: str
    clause_number: Optional[str] = None
    content: str
    score: float
    page_number: Optional[int] = None
    assets: List[AssetInfo] = []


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
    doc_type: Optional[str] = None
    clause_count: int = 0
    chunk_count: int = 0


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


class ChangeItem(BaseModel):
    type: str = Field(..., pattern=r"^(format|language|error|structure)$")
    severity: str = Field(..., pattern=r"^(error|warning|suggestion)$")
    original: str
    revised: str
    reason: str
    source: str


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


class WritingSessionListItem(BaseModel):
    session_id: str
    title: str
    doc_type: str
    status: str
    created_at: str
    updated_at: str


class OutlineResponse(BaseModel):
    outline: List[str]
    suggestions: List[str] = []
    session_id: Optional[str] = None
    fallback_message: Optional[str] = None


class DraftResponse(BaseModel):
    session_id: str
    final_text: str
    error: Optional[str] = None


# ── Document Writing Assistant ──

class WritingOptions(BaseModel):
    check_format: bool = True
    check_language: bool = True
    check_errors: bool = True


class WritingRequest(BaseModel):
    doc_type: str = Field(..., min_length=1, max_length=50)
    input_method: str = Field(..., pattern=r"^(paste|upload)$")
    input_text: Optional[str] = Field(None, max_length=50000)
    options: WritingOptions = Field(default_factory=WritingOptions)

    @model_validator(mode="after")
    def validate_paste_has_text(self):
        if self.input_method == "paste" and not self.input_text:
            raise ValueError("input_text is required when input_method is 'paste'")
        return self


class StandardRef(BaseModel):
    doc_code: str
    clause_number: str = ""
    clause_title: str = ""
    content: str = ""


class WritingResponse(BaseModel):
    session_id: str
    doc_type: str
    input_method: str
    revised_text: str
    changes: List[ChangeItem] = []
    referenced_standards: List[StandardRef] = []
    word_download_url: Optional[str] = None
