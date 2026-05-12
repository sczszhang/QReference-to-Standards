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


@dataclass
class Clause:
    id: int
    doc_id: int
    clause_number: Optional[str]
    title: Optional[str]
    content: str
    page_number: Optional[int]
    section_path: Optional[str]
    created_at: datetime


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
