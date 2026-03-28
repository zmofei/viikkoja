from datetime import datetime
from uuid import uuid4

from pydantic import BaseModel, Field

# ── Source policy classes (per V1 doc)

class ResearchSource(BaseModel):
    url: str
    title: str
    source_class: str  # "primary" | "secondary" | "community"
    language: str = "fi"  # source language
    publication_date: str | None = None
    notes: str = ""
    content_text: str | None = None  # extracted page content
    summary_zh: str | None = None  # LLM-translated summary
    is_seed: bool = True  # False for pages discovered via link-following
    collected_at: datetime = Field(default_factory=datetime.now)


class InterviewMaterial(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:8])
    type: str  # "transcript" | "text_notes" | "guided_qa"
    speaker: str
    content: str  # transcribed or pasted text
    source_file: str | None = None  # original audio path
    collected_at: datetime = Field(default_factory=datetime.now)


# ── Evidence pack

class Claim(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:8])
    text: str
    confidence: str  # "high" | "medium" | "low"
    supporting_sources: list[str] = []  # source URLs or interview IDs
    contradictions: list[str] = []
    from_interview: bool = False


class DirectQuote(BaseModel):
    text: str
    source: str  # URL or interview ID
    speaker: str | None = None


class EvidencePack(BaseModel):
    topic: str
    audience: str
    claims: list[Claim] = []
    direct_quotes: list[DirectQuote] = []
    open_questions: list[str] = []
    frozen: bool = False
    frozen_at: datetime | None = None


# ── Writing artifacts

class Outline(BaseModel):
    hook: str
    sections: list[dict] = []  # [{title, key_points: [str]}]
    closing_takeaway: str = ""


class Draft(BaseModel):
    version: int
    content_md: str
    created_at: datetime = Field(default_factory=datetime.now)


class CritiqueScore(BaseModel):
    factual_accuracy: float  # 0-10
    source_quality: float
    clarity: float
    narrative_flow: float
    audience_fit: float
    spoken_naturalness: float
    unsupported_claims: int = 0  # penalty count
    total: float = 0.0
    revision_instructions: str = ""
    redirect_to: str | None = None  # "research" | "writing" | None (pass)
    created_at: datetime = Field(default_factory=datetime.now)


# ── Brief

class Brief(BaseModel):
    topic: str
    public_title: str = ""  # optional publish-only title; keep topic optimized for research
    url_slug: str = ""  # short alphabetic slug for public URL (e.g. "asumistuki")
    audience: str = "芬兰华人"  # Chinese residents in Finland
    tone: str = "informative"  # informative | conversational | investigative
    target_length_minutes: int = 15  # podcast target
    seed_urls: list[str] = []  # human-curated authority URLs
    allowed_domains: list[str] = []  # domains to follow links into
    max_follow_pages: int = 20  # global cap on total followed pages
    max_depth: int = 2  # how many levels deep to follow links
    must_cover: list[str] = []
    must_avoid: list[str] = []
    sensitive: bool = False  # requires evidence gate
    approved: bool = False
    approved_at: datetime | None = None


# ── Episode (top-level container)

EPISODE_STATUSES = [
    "brief",
    "collecting",
    "researched",
    "verifying",
    "verified",
    "writing",
    "drafted",
    "critiquing",
    "critiqued",
    "revising",
    "revised",
    "approved",
    "rendering",
    "published",
]


class Episode(BaseModel):
    id: str  # slug, e.g. "2026-03-20-housing-benefits"
    region: str = "finland"
    status: str = "brief"
    brief: Brief | None = None
    sources: list[ResearchSource] = []
    interviews: list[InterviewMaterial] = []
    evidence: EvidencePack | None = None
    outline: Outline | None = None
    drafts: list[Draft] = []
    critiques: list[CritiqueScore] = []
    final_script_md: str | None = None
    article_html: str | None = None
    audio_path: str | None = None
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)
