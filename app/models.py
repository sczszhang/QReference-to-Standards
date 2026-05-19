from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class User:
    id: int
    username: str
    password_hash: str
    role: str  # 'admin' | 'user'
    created_at: datetime


@dataclass
class Document:
    id: int
    title: str
    code: Optional[str]
    description: Optional[str]
    filename: Optional[str]
    file_path: Optional[str]
    page_count: int
    status: str  # 'pending' | 'processing' | 'done' | 'failed'
    created_at: datetime
    content_md: Optional[str] = None
    md_status: str = "pending"


@dataclass
class Clause:
    id: int
    doc_id: int
    standard_code: Optional[str] = None
    chapter_title: Optional[str] = None
    clause_number: Optional[str] = None
    clause_title: Optional[str] = None
    content: str = ""
    clause_type: str = "normal"
    mandatory_type: Optional[str] = None
    section_path: Optional[str] = None
    keywords: Optional[str] = None
    auto_keywords: Optional[str] = None
    page_number: Optional[int] = None
    is_corrected: int = 0
    created_at: Optional[str] = None
    md_offset: Optional[int] = None
    md_length: Optional[int] = None


@dataclass
class Figure:
    id: int
    doc_id: int
    page_number: int
    bbox_json: str
    caption: Optional[str]
    image_path: Optional[str]
    figure_type: str
    created_at: datetime


@dataclass
class SearchResult:
    clause_id: int
    clause_number: Optional[str]
    content: str
    page_number: Optional[int]
    document_title: str
    document_code: Optional[str]
    score: float
    doc_id: Optional[int] = None


@dataclass
class StandardAsset:
    id: int
    doc_id: int
    asset_type: str  # 'figure' | 'table' | 'equation'
    local_id: str
    caption: Optional[str]
    content: Optional[str]
    image_path: Optional[str]
    page_number: Optional[int]
    bbox_json: Optional[str]
    created_at: datetime


@dataclass
class ClauseReview:
    id: int
    clause_id: int
    reviewer_id: Optional[int]
    status: str  # 'pending' | 'passed' | 'rejected' | 'uncertain'
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    version: int


@dataclass
class ReviewComment:
    id: int
    clause_id: int
    reviewer_id: int
    comment_type: str
    target_text: Optional[str]
    suggestion: Optional[str]
    resolved: bool
    created_at: datetime


@dataclass
class OcrJob:
    id: int
    doc_id: int
    stage: str
    status: str
    error_message: Optional[str]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
