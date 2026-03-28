import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

SCHEMA = """
CREATE TABLE IF NOT EXISTS published_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    published_date TEXT NOT NULL,
    title TEXT,
    source_name TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(region, canonical_url)
);

CREATE INDEX IF NOT EXISTS idx_published_articles_recent
ON published_articles(region, published_date);

CREATE TABLE IF NOT EXISTS published_idioms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region TEXT NOT NULL,
    expression TEXT NOT NULL,
    expression_norm TEXT NOT NULL,
    published_date TEXT NOT NULL,
    meaning_zh TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(region, expression_norm)
);

CREATE INDEX IF NOT EXISTS idx_published_idioms_recent
ON published_idioms(region, published_date);

CREATE TABLE IF NOT EXISTS weekly_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region TEXT NOT NULL,
    source_name TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    description TEXT,
    content TEXT,
    published_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    guid TEXT NOT NULL,
    score REAL NOT NULL,
    category TEXT NOT NULL,
    title_zh TEXT NOT NULL,
    summary_zh TEXT NOT NULL,
    sentiment TEXT NOT NULL,
    report_date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(region, guid)
);

CREATE INDEX IF NOT EXISTS idx_weekly_articles_date
ON weekly_articles(region, report_date);

CREATE TABLE IF NOT EXISTS weekly_highlights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region TEXT NOT NULL,
    report_date TEXT NOT NULL,
    highlights_md TEXT NOT NULL,
    article_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(region, report_date)
);

CREATE INDEX IF NOT EXISTS idx_weekly_highlights_date
ON weekly_highlights(region, report_date);
"""


def canonicalize_article_url(url: str) -> str:
    """Normalize article URLs for cross-run deduplication."""
    if not url:
        return ""

    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return url.strip()

    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, "", ""))


def normalize_idiom_expression(expression: str) -> str:
    """Normalize idiom expressions for cross-run deduplication."""
    return " ".join(expression.strip().lower().split())


class PublishedDedupStore:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def was_published_recently(
        self,
        region: str,
        canonical_url: str,
        report_date: date,
        keep_days: int,
    ) -> bool:
        if not canonical_url:
            return False

        cutoff = (report_date - timedelta(days=keep_days)).isoformat()
        row = self.conn.execute(
            """SELECT 1 FROM published_articles
               WHERE region = ? AND canonical_url = ? AND published_date >= ?""",
            (region, canonical_url, cutoff),
        ).fetchone()
        return row is not None

    def filter_recent(
        self,
        region: str,
        articles: list[dict],
        report_date: date,
        keep_days: int,
    ) -> tuple[list[dict], int]:
        filtered: list[dict] = []
        removed = 0

        for article in articles:
            canonical_url = canonicalize_article_url(article.get("url", ""))
            article["canonical_url"] = canonical_url
            if self.was_published_recently(region, canonical_url, report_date, keep_days):
                removed += 1
                continue
            filtered.append(article)

        return filtered, removed

    def record_published(
        self,
        region: str,
        report_date: date,
        articles: list[dict],
    ):
        now = datetime.now(timezone.utc).isoformat()
        for article in articles:
            canonical_url = article.get("canonical_url") or canonicalize_article_url(
                article.get("url", "")
            )
            if not canonical_url:
                continue

            self.conn.execute(
                """INSERT INTO published_articles
                   (region, canonical_url, published_date, title, source_name, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(region, canonical_url) DO UPDATE SET
                       published_date = excluded.published_date,
                       title = excluded.title,
                       source_name = excluded.source_name,
                       created_at = excluded.created_at""",
                (
                    region,
                    canonical_url,
                    report_date.isoformat(),
                    article.get("title_zh") or article.get("title"),
                    article.get("source_name"),
                    now,
                ),
            )

        self.conn.commit()

    def purge_same_day(self, region: str, report_date: date) -> int:
        """Remove dedup entries recorded for the given date, allowing clean re-runs."""
        cursor = self.conn.execute(
            "DELETE FROM published_articles WHERE region = ? AND published_date = ?",
            (region, report_date.isoformat()),
        )
        self.conn.commit()
        return cursor.rowcount

    def purge_old_entries(self, report_date: date, keep_days: int) -> int:
        cutoff = (report_date - timedelta(days=keep_days)).isoformat()
        cursor = self.conn.execute(
            "DELETE FROM published_articles WHERE published_date < ?",
            (cutoff,),
        )
        self.conn.commit()
        return cursor.rowcount

    def get_recent_idioms(self, region: str, report_date: date, keep_days: int) -> list[str]:
        cutoff = (report_date - timedelta(days=keep_days)).isoformat()
        rows = self.conn.execute(
            """SELECT expression FROM published_idioms
               WHERE region = ? AND published_date >= ?
               ORDER BY published_date DESC, created_at DESC""",
            (region, cutoff),
        ).fetchall()
        return [row["expression"] for row in rows]

    def is_idiom_recent(
        self,
        region: str,
        expression: str,
        report_date: date,
        keep_days: int,
    ) -> bool:
        expression_norm = normalize_idiom_expression(expression)
        if not expression_norm:
            return False

        cutoff = (report_date - timedelta(days=keep_days)).isoformat()
        row = self.conn.execute(
            """SELECT 1 FROM published_idioms
               WHERE region = ? AND expression_norm = ? AND published_date >= ?""",
            (region, expression_norm, cutoff),
        ).fetchone()
        return row is not None

    def record_idiom(self, region: str, report_date: date, idiom: dict | None):
        if not idiom:
            return

        expression = (idiom.get("expression") or "").strip()
        expression_norm = normalize_idiom_expression(expression)
        if not expression_norm:
            return

        self.conn.execute(
            """INSERT INTO published_idioms
               (region, expression, expression_norm, published_date, meaning_zh, created_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(region, expression_norm) DO UPDATE SET
                   expression = excluded.expression,
                   published_date = excluded.published_date,
                   meaning_zh = excluded.meaning_zh,
                   created_at = excluded.created_at""",
            (
                region,
                expression,
                expression_norm,
                report_date.isoformat(),
                idiom.get("meaning_zh"),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        self.conn.commit()

    def purge_old_idioms(self, report_date: date, keep_days: int) -> int:
        cutoff = (report_date - timedelta(days=keep_days)).isoformat()
        cursor = self.conn.execute(
            "DELETE FROM published_idioms WHERE published_date < ?",
            (cutoff,),
        )
        self.conn.commit()
        return cursor.rowcount

    # ── Weekly article storage (for Sunday podcast)

    def record_weekly_article(self, region: str, report_date: date, article: dict):
        """Store an article for weekly podcast consumption.

        Called during daily pipeline for each article included in the report.
        ``article`` is a dict from get_top_articles() with all raw + analyzed fields.
        """
        canonical_url = article.get("canonical_url") or canonicalize_article_url(
            article.get("url", "")
        )
        self.conn.execute(
            """INSERT INTO weekly_articles
               (region, source_name, title, url, canonical_url, description,
                content, published_at, fetched_at, guid, score, category,
                title_zh, summary_zh, sentiment, report_date, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(region, guid) DO UPDATE SET
                   score = excluded.score,
                   category = excluded.category,
                   title_zh = excluded.title_zh,
                   summary_zh = excluded.summary_zh,
                   sentiment = excluded.sentiment,
                   report_date = excluded.report_date,
                   created_at = excluded.created_at""",
            (
                region,
                article.get("source_name", ""),
                article.get("title", ""),
                article.get("url", ""),
                canonical_url,
                article.get("description"),
                article.get("content"),
                article.get("published_at", ""),
                article.get("fetched_at", ""),
                article.get("guid", ""),
                article.get("score", 0.0),
                article.get("category", ""),
                article.get("title_zh", ""),
                article.get("summary_zh", ""),
                article.get("sentiment", ""),
                report_date.isoformat(),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        self.conn.commit()

    def get_weekly_articles(
        self,
        region: str,
        end_date: date,
        days: int = 7,
        min_score: float = 5.0,
    ) -> list[dict]:
        """Get articles from the past ``days`` days for weekly podcast.

        Returns all stored fields sorted by score DESC.
        """
        cutoff = (end_date - timedelta(days=days)).isoformat()
        rows = self.conn.execute(
            """SELECT * FROM weekly_articles
               WHERE region = ? AND report_date >= ? AND report_date <= ? AND score >= ?
               ORDER BY score DESC""",
            (region, cutoff, end_date.isoformat(), min_score),
        ).fetchall()
        return [dict(row) for row in rows]

    def purge_old_weekly_articles(self, report_date: date, keep_days: int = 30) -> int:
        """Delete weekly_articles older than keep_days."""
        cutoff = (report_date - timedelta(days=keep_days)).isoformat()
        cursor = self.conn.execute(
            "DELETE FROM weekly_articles WHERE report_date < ?",
            (cutoff,),
        )
        self.conn.commit()
        return cursor.rowcount

    # ── Weekly highlights storage

    def record_weekly_highlight(
        self, region: str, report_date: date, highlights_md: str, article_count: int
    ):
        """Store daily highlights for weekly podcast context."""
        self.conn.execute(
            """INSERT INTO weekly_highlights
               (region, report_date, highlights_md, article_count, created_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(region, report_date) DO UPDATE SET
                   highlights_md = excluded.highlights_md,
                   article_count = excluded.article_count,
                   created_at = excluded.created_at""",
            (
                region,
                report_date.isoformat(),
                highlights_md,
                article_count,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        self.conn.commit()

    def get_weekly_highlights(self, region: str, end_date: date, days: int = 7) -> list[dict]:
        """Get daily highlights from the past ``days`` days, ordered by date ASC."""
        cutoff = (end_date - timedelta(days=days)).isoformat()
        rows = self.conn.execute(
            """SELECT * FROM weekly_highlights
               WHERE region = ? AND report_date >= ? AND report_date <= ?
               ORDER BY report_date ASC""",
            (region, cutoff, end_date.isoformat()),
        ).fetchall()
        return [dict(row) for row in rows]

    def purge_old_weekly_highlights(self, report_date: date, keep_days: int = 30) -> int:
        """Delete weekly_highlights older than keep_days."""
        cutoff = (report_date - timedelta(days=keep_days)).isoformat()
        cursor = self.conn.execute(
            "DELETE FROM weekly_highlights WHERE report_date < ?",
            (cutoff,),
        )
        self.conn.commit()
        return cursor.rowcount
