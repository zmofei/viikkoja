import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from newsbot.models import AnalyzedArticle, DailyReport, RawArticle

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_name TEXT NOT NULL,
    region TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    description TEXT,
    content TEXT,
    published_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    guid TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    UNIQUE(guid)
);

CREATE TABLE IF NOT EXISTS analyzed_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL REFERENCES raw_articles(id),
    score REAL NOT NULL,
    category TEXT NOT NULL,
    title_zh TEXT NOT NULL,
    summary_zh TEXT NOT NULL,
    title_en TEXT NOT NULL DEFAULT '',
    summary_en TEXT NOT NULL DEFAULT '',
    sentiment TEXT NOT NULL,
    analyzed_at TEXT NOT NULL,
    UNIQUE(article_id)
);

CREATE TABLE IF NOT EXISTS daily_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region TEXT NOT NULL,
    date TEXT NOT NULL,
    edition TEXT NOT NULL DEFAULT 'morning',
    highlights_md TEXT NOT NULL,
    audio_brief_md TEXT,
    full_report_md TEXT NOT NULL,
    full_report_html TEXT NOT NULL,
    audio_path TEXT,
    audio_duration TEXT,
    audio_size INTEGER,
    idiom_json TEXT,
    categories_json TEXT,
    article_count INTEGER NOT NULL,
    generated_at TEXT NOT NULL,
    UNIQUE(region, date)
);

CREATE TABLE IF NOT EXISTS unknown_nouns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region TEXT NOT NULL,
    name TEXT NOT NULL,
    seen_date TEXT NOT NULL,
    UNIQUE(region, name, seen_date)
);

CREATE INDEX IF NOT EXISTS idx_raw_articles_region_status ON raw_articles(region, status);
CREATE INDEX IF NOT EXISTS idx_raw_articles_guid ON raw_articles(guid);
CREATE INDEX IF NOT EXISTS idx_analyzed_articles_score ON analyzed_articles(score);
CREATE INDEX IF NOT EXISTS idx_unknown_nouns_region ON unknown_nouns(region);

CREATE TABLE IF NOT EXISTS episodes (
    id TEXT PRIMARY KEY,
    region TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'brief',
    topic TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_episodes_region_status ON episodes(region, status);
"""


class Database:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self):
        """Add columns that may be missing from older databases."""
        # ── daily_reports: drop legacy 'slot' column by rebuilding the table
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(daily_reports)")}
        if "slot" in cols:
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS daily_reports_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    region TEXT NOT NULL,
                    date TEXT NOT NULL,
                    highlights_md TEXT NOT NULL,
                    audio_brief_md TEXT,
                    full_report_md TEXT NOT NULL,
                    full_report_html TEXT NOT NULL,
                    audio_path TEXT,
                    audio_duration TEXT,
                    audio_size INTEGER,
                    idiom_json TEXT,
                    categories_json TEXT,
                    article_count INTEGER NOT NULL,
                    generated_at TEXT NOT NULL,
                    UNIQUE(region, date)
                );
                INSERT OR REPLACE INTO daily_reports_new
                    (id, region, date, highlights_md, audio_brief_md, full_report_md,
                     full_report_html, audio_path, audio_duration, audio_size,
                     idiom_json, categories_json, article_count, generated_at)
                SELECT id, region, date, highlights_md, audio_brief_md, full_report_md,
                       full_report_html, audio_path, audio_duration, audio_size,
                       idiom_json, categories_json, article_count, generated_at
                FROM daily_reports;
                DROP TABLE daily_reports;
                ALTER TABLE daily_reports_new RENAME TO daily_reports;
            """)
            # Re-read columns after rebuild
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(daily_reports)")}

        # ── daily_reports column migrations
        if "audio_brief_md" not in cols:
            self.conn.execute("ALTER TABLE daily_reports ADD COLUMN audio_brief_md TEXT")
        if "audio_duration" not in cols:
            self.conn.execute("ALTER TABLE daily_reports ADD COLUMN audio_duration TEXT")
        if "audio_size" not in cols:
            self.conn.execute("ALTER TABLE daily_reports ADD COLUMN audio_size INTEGER")
        if "idiom_json" not in cols:
            self.conn.execute("ALTER TABLE daily_reports ADD COLUMN idiom_json TEXT")
        if "categories_json" not in cols:
            self.conn.execute("ALTER TABLE daily_reports ADD COLUMN categories_json TEXT")
        if "edition" not in cols:
            self.conn.execute(
                "ALTER TABLE daily_reports ADD COLUMN edition TEXT NOT NULL DEFAULT 'morning'"
            )

        # ── analyzed_articles migrations
        ana_cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(analyzed_articles)")}
        if "title_en" not in ana_cols:
            self.conn.execute("ALTER TABLE analyzed_articles ADD COLUMN title_en TEXT NOT NULL DEFAULT ''")
        if "summary_en" not in ana_cols:
            self.conn.execute("ALTER TABLE analyzed_articles ADD COLUMN summary_en TEXT NOT NULL DEFAULT ''")

        # ── raw_articles migrations
        raw_cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(raw_articles)")}
        if "content" not in raw_cols:
            self.conn.execute("ALTER TABLE raw_articles ADD COLUMN content TEXT")

        self.conn.commit()

    def close(self):
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    # ── Raw articles

    def insert_article(self, article: RawArticle) -> int | None:
        """Insert article, return id. Returns None if duplicate (guid exists)."""
        try:
            cursor = self.conn.execute(
                """INSERT INTO raw_articles
                   (source_name, region, title, url, description, content,
                    published_at, fetched_at, guid, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    article.source_name,
                    article.region,
                    article.title,
                    article.url,
                    article.description,
                    article.content,
                    article.published_at.isoformat(),
                    article.fetched_at.isoformat(),
                    article.guid,
                    article.status,
                ),
            )
            self.conn.commit()
            return cursor.lastrowid
        except sqlite3.IntegrityError:
            return None

    def get_pending_articles(self, region: str) -> list[RawArticle]:
        rows = self.conn.execute(
            "SELECT * FROM raw_articles WHERE region = ? AND status = 'pending'",
            (region,),
        ).fetchall()
        keys = rows[0].keys() if rows else []
        return [
            RawArticle(
                id=r["id"],
                source_name=r["source_name"],
                region=r["region"],
                title=r["title"],
                url=r["url"],
                description=r["description"],
                content=r["content"] if "content" in keys else None,
                published_at=datetime.fromisoformat(r["published_at"]),
                fetched_at=datetime.fromisoformat(r["fetched_at"]),
                guid=r["guid"],
                status=r["status"],
            )
            for r in rows
        ]

    def mark_article_analyzed(self, article_id: int):
        self.conn.execute(
            "UPDATE raw_articles SET status = 'analyzed' WHERE id = ?",
            (article_id,),
        )
        self.conn.commit()

    # ── Analyzed articles

    def insert_analyzed(self, analyzed: AnalyzedArticle) -> int | None:
        try:
            cursor = self.conn.execute(
                """INSERT INTO analyzed_articles
                   (article_id, score, category, title_zh, summary_zh,
                    title_en, summary_en, sentiment, analyzed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    analyzed.article_id,
                    analyzed.score,
                    analyzed.category,
                    analyzed.title_zh,
                    analyzed.summary_zh,
                    analyzed.title_en,
                    analyzed.summary_en,
                    analyzed.sentiment,
                    analyzed.analyzed_at.isoformat(),
                ),
            )
            self.conn.commit()
            return cursor.lastrowid
        except sqlite3.IntegrityError:
            return None

    def get_top_articles(
        self,
        region: str,
        since: datetime,
        min_score: float,
    ) -> list[dict]:
        """Get analyzed articles fetched since a cutoff time, scored above threshold."""
        query = """SELECT r.*, a.score, a.category, a.title_zh, a.summary_zh,
                          a.title_en, a.summary_en, a.sentiment
               FROM raw_articles r
               JOIN analyzed_articles a ON a.article_id = r.id
               WHERE r.region = ?
                  AND r.fetched_at >= ?
                  AND a.score >= ?
               ORDER BY a.score DESC"""
        rows = self.conn.execute(query, (region, since.isoformat(), min_score)).fetchall()
        return [dict(r) for r in rows]

    def get_all_articles(
        self,
        region: str,
        since: datetime,
        limit: int = 20,
    ) -> list[dict]:
        """Get all analyzed articles fetched since a cutoff time, sorted by score."""
        query = """SELECT r.*, a.score, a.category, a.title_zh, a.summary_zh,
                          a.title_en, a.summary_en, a.sentiment
               FROM raw_articles r
               JOIN analyzed_articles a ON a.article_id = r.id
               WHERE r.region = ?
                  AND r.fetched_at >= ?
               ORDER BY a.score DESC
               LIMIT ?"""
        rows = self.conn.execute(query, (region, since.isoformat(), limit)).fetchall()
        return [dict(r) for r in rows]

    # ── Daily reports

    def upsert_report(self, report: DailyReport) -> int | None:
        """Insert a new report or update content fields of an existing one.

        Audio fields (audio_path, audio_duration, audio_size) are preserved
        on update so that --skip-audio re-runs keep the existing audio.
        """
        cursor = self.conn.execute(
            """INSERT INTO daily_reports
               (region, date, edition, highlights_md, audio_brief_md, full_report_md,
                full_report_html, audio_path, audio_duration, audio_size,
                idiom_json, categories_json, article_count, generated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(region, date) DO UPDATE SET
                   edition = excluded.edition,
                   highlights_md = excluded.highlights_md,
                   audio_brief_md = excluded.audio_brief_md,
                   full_report_md = excluded.full_report_md,
                   full_report_html = excluded.full_report_html,
                   idiom_json = excluded.idiom_json,
                   categories_json = excluded.categories_json,
                   article_count = excluded.article_count,
                   generated_at = excluded.generated_at""",
            (
                report.region,
                report.date.isoformat(),
                report.edition,
                report.highlights_md,
                report.audio_brief_md,
                report.full_report_md,
                report.full_report_html,
                report.audio_path,
                report.audio_duration,
                report.audio_size,
                report.idiom_json,
                report.categories_json,
                report.article_count,
                report.generated_at.isoformat(),
            ),
        )
        self.conn.commit()
        return cursor.lastrowid

    def update_report_audio(
        self,
        region: str,
        report_date: date,
        audio_path: str,
        audio_duration: str,
        audio_size: int,
    ):
        """Persist Mandarin audio metadata."""
        self.conn.execute(
            """UPDATE daily_reports
               SET audio_path = ?, audio_duration = ?, audio_size = ?
               WHERE region = ? AND date = ?""",
            (audio_path, audio_duration, audio_size, region, report_date.isoformat()),
        )
        self.conn.commit()

    def get_report(self, region: str, report_date: date) -> DailyReport | None:
        row = self.conn.execute(
            "SELECT * FROM daily_reports WHERE region = ? AND date = ?",
            (region, report_date.isoformat()),
        ).fetchone()
        if not row:
            return None
        return self._row_to_report(row)

    def get_recent_reports(self, region: str, limit: int = 14) -> list[DailyReport]:
        rows = self.conn.execute(
            "SELECT * FROM daily_reports WHERE region = ? ORDER BY date DESC LIMIT ?",
            (region, limit),
        ).fetchall()
        return [self._row_to_report(r) for r in rows]

    def get_recent_reports_multi(self, regions: list[str], limit: int = 30) -> list[DailyReport]:
        """Get recent reports from multiple regions, sorted newest first."""
        placeholders = ",".join("?" for _ in regions)
        rows = self.conn.execute(
            f"SELECT * FROM daily_reports WHERE region IN ({placeholders}) "
            "ORDER BY date DESC, region DESC LIMIT ?",
            (*regions, limit),
        ).fetchall()
        return [self._row_to_report(r) for r in rows]

    def get_recent_reports_before(
        self,
        region: str,
        *,
        before_date: date,
        days: int = 7,
    ) -> list[DailyReport]:
        """Return reports before a target date within a rolling day window."""
        window_start = (before_date - timedelta(days=days)).isoformat()
        rows = self.conn.execute(
            """SELECT * FROM daily_reports
               WHERE region = ? AND date >= ? AND date < ?
               ORDER BY date DESC""",
            (region, window_start, before_date.isoformat()),
        ).fetchall()
        return [self._row_to_report(r) for r in rows]

    def _row_to_report(self, row: sqlite3.Row) -> DailyReport:
        keys = row.keys()
        return DailyReport(
            id=row["id"],
            region=row["region"],
            date=date.fromisoformat(row["date"]),
            edition=row["edition"] if "edition" in keys else "morning",
            highlights_md=row["highlights_md"],
            audio_brief_md=row["audio_brief_md"] if "audio_brief_md" in keys else None,
            full_report_md=row["full_report_md"],
            full_report_html=row["full_report_html"],
            audio_path=row["audio_path"],
            audio_duration=row["audio_duration"] if "audio_duration" in keys else None,
            audio_size=row["audio_size"] if "audio_size" in keys else None,
            idiom_json=row["idiom_json"] if "idiom_json" in keys else None,
            categories_json=row["categories_json"] if "categories_json" in keys else None,
            article_count=row["article_count"],
            generated_at=datetime.fromisoformat(row["generated_at"]),
        )

    # ── Unknown proper nouns

    def record_unknown_nouns(self, region: str, report_date: date, names: list[str]):
        """Record unknown proper nouns found in translated text."""
        for name in names:
            try:
                self.conn.execute(
                    """INSERT INTO unknown_nouns (region, name, seen_date)
                       VALUES (?, ?, ?)""",
                    (region, name, report_date.isoformat()),
                )
            except sqlite3.IntegrityError:
                pass  # already recorded for this date
        self.conn.commit()

    def get_frequent_unknown_nouns(
        self, region: str, min_count: int = 2,
    ) -> list[dict]:
        """Get unknown nouns sorted by frequency, for glossary review."""
        rows = self.conn.execute(
            """SELECT name, COUNT(*) as freq, MAX(seen_date) as last_seen
               FROM unknown_nouns WHERE region = ?
               GROUP BY name HAVING freq >= ?
               ORDER BY freq DESC""",
            (region, min_count),
        ).fetchall()
        return [dict(r) for r in rows]

    # ── Cleanup

    def purge_old_data(self, keep_days: int = 7) -> int:
        """Delete reports and articles older than keep_days."""
        cutoff = (date.today() - timedelta(days=keep_days)).isoformat()
        # Old reports
        cursor = self.conn.execute(
            "DELETE FROM daily_reports WHERE date < ?",
            (cutoff,),
        )
        removed_reports = cursor.rowcount
        # Analyzed articles for old raw articles
        self.conn.execute(
            """DELETE FROM analyzed_articles WHERE article_id IN (
                SELECT id FROM raw_articles WHERE date(fetched_at) < ?)""",
            (cutoff,),
        )
        # Old raw articles
        self.conn.execute(
            "DELETE FROM raw_articles WHERE date(fetched_at) < ?",
            (cutoff,),
        )
        # unknown_nouns intentionally NOT purged — accumulates for glossary review
        self.conn.commit()
        return removed_reports
