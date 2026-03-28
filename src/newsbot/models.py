from datetime import date, datetime

from pydantic import BaseModel


class Source(BaseModel):
    name: str
    feed_url: str
    language: str  # "fi" | "en"
    region: str  # "finland"


class RawArticle(BaseModel):
    id: int | None = None
    source_name: str
    region: str
    title: str
    url: str
    description: str | None = None
    published_at: datetime
    fetched_at: datetime
    guid: str
    content: str | None = None  # full article body text
    status: str = "pending"  # pending | analyzed | skipped


class AnalyzedArticle(BaseModel):
    id: int | None = None
    article_id: int
    score: float  # 0-10
    category: str  # "政治与政府", "经济与商业", etc.
    title_zh: str
    summary_zh: str  # 2-3 sentence Chinese summary
    title_en: str = ""
    summary_en: str = ""  # 2-3 sentence English summary
    sentiment: str  # positive | negative | neutral
    analyzed_at: datetime


class DailyReport(BaseModel):
    id: int | None = None
    region: str
    date: date
    edition: str = "morning"  # "morning" | "evening"
    highlights_md: str  # Concise webpage highlights in Chinese
    audio_brief_md: str | None = None  # Richer audio-only briefing seed in Chinese
    full_report_md: str
    full_report_html: str
    audio_path: str | None = None
    audio_duration: str | None = None  # "MM:SS" for podcast RSS
    audio_size: int | None = None  # file size in bytes for RSS enclosure
    idiom_json: str | None = None  # Finnish idiom of the day as JSON
    categories_json: str | None = None  # Rendered category/article payload for downstream reuse
    article_count: int
    generated_at: datetime

    @property
    def stem(self) -> str:
        """File stem: YYYY-MM-DD or YYYY-MM-DD-evening."""
        base = self.date.isoformat()
        return f"{base}-evening" if self.edition == "evening" else base


class RegionConfig(BaseModel):
    name: str
    slug: str
    timezone: str
    publish_hour: int
    source_languages: list[str]  # input languages
    output_language: str  # "zh"
    sources: list[Source]
    categories: list[str]
    scoring_context: str
