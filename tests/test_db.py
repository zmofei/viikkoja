import sqlite3
from datetime import date, datetime, timezone

from newsbot.db import Database
from newsbot.models import DailyReport


def test_schema_creates_tables(tmp_db):
    """Fresh DB has all three tables."""
    tables = {
        r[0]
        for r in tmp_db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    assert "raw_articles" in tables
    assert "analyzed_articles" in tables
    assert "daily_reports" in tables


def test_daily_reports_has_audio_columns(tmp_db):
    """daily_reports schema includes persisted media and render payload columns."""
    cols = {r["name"] for r in tmp_db.conn.execute("PRAGMA table_info(daily_reports)")}
    assert "audio_brief_md" in cols
    assert "audio_path" in cols
    assert "audio_duration" in cols
    assert "audio_size" in cols
    assert "categories_json" in cols


def test_insert_and_get_report_roundtrip(db_with_report):
    """Insert a report, get it back, verify all fields including audio metadata."""
    db, original = db_with_report
    retrieved = db.get_report("finland", date(2026, 3, 10))

    assert retrieved is not None
    assert retrieved.region == original.region
    assert retrieved.date == original.date
    assert retrieved.highlights_md == original.highlights_md
    assert retrieved.audio_brief_md == original.audio_brief_md
    assert retrieved.article_count == original.article_count
    assert retrieved.audio_path == original.audio_path
    assert retrieved.audio_duration == original.audio_duration
    assert retrieved.audio_size == original.audio_size
    assert retrieved.categories_json == original.categories_json


def test_update_report_audio(tmp_db, sample_report_no_audio):
    """Core fix: update_report_audio() persists audio metadata after initial insert."""
    # Insert report without audio (simulates upsert_report before audio generation)
    tmp_db.upsert_report(sample_report_no_audio)

    # Verify audio fields are None initially
    report = tmp_db.get_report("finland", date(2026, 3, 11))
    assert report is not None
    assert report.audio_path is None
    assert report.audio_duration is None
    assert report.audio_size is None

    # Update with audio metadata (simulates post-audio-generation step)
    tmp_db.update_report_audio(
        "finland",
        date(2026, 3, 11),
        "data/output/reports/2026-03-11.mp3",
        "3:45",
        234567,
    )

    # Verify audio fields are now populated
    report = tmp_db.get_report("finland", date(2026, 3, 11))
    assert report.audio_path == "data/output/reports/2026-03-11.mp3"
    assert report.audio_duration == "3:45"
    assert report.audio_size == 234567


def test_migrate_adds_missing_columns(tmp_path):
    """_migrate() adds newer daily_reports columns to older databases."""
    db_path = tmp_path / "old.db"

    # Create a DB with the old schema (no audio_duration/audio_size)
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS raw_articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_name TEXT NOT NULL, region TEXT NOT NULL,
            title TEXT NOT NULL, url TEXT NOT NULL, description TEXT,
            published_at TEXT NOT NULL, fetched_at TEXT NOT NULL,
            guid TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            UNIQUE(guid)
        );
        CREATE TABLE IF NOT EXISTS analyzed_articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            article_id INTEGER NOT NULL REFERENCES raw_articles(id),
            score REAL NOT NULL, category TEXT NOT NULL,
            title_zh TEXT NOT NULL, summary_zh TEXT NOT NULL,
            sentiment TEXT NOT NULL, analyzed_at TEXT NOT NULL,
            UNIQUE(article_id)
        );
        CREATE TABLE IF NOT EXISTS daily_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            region TEXT NOT NULL, date TEXT NOT NULL,
            highlights_md TEXT NOT NULL, full_report_md TEXT NOT NULL,
            full_report_html TEXT NOT NULL, audio_path TEXT,
            article_count INTEGER NOT NULL, generated_at TEXT NOT NULL,
            UNIQUE(region, date)
        );
    """)
    conn.close()

    # Verify columns are missing before migration
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(daily_reports)")}
    assert "audio_duration" not in cols
    assert "audio_size" not in cols
    assert "audio_brief_md" not in cols
    assert "categories_json" not in cols
    conn.close()

    # Opening Database triggers _migrate()
    db = Database(db_path)
    cols = {r["name"] for r in db.conn.execute("PRAGMA table_info(daily_reports)")}
    assert "audio_brief_md" in cols
    assert "audio_duration" in cols
    assert "audio_size" in cols
    assert "categories_json" in cols
    db.close()


def test_get_recent_reports_includes_audio_metadata(tmp_db, sample_report):
    """get_recent_reports() returns reports with populated audio fields."""
    # Insert two reports with audio metadata
    tmp_db.upsert_report(sample_report)

    report2 = DailyReport(
        region="finland",
        date=date(2026, 3, 9),
        highlights_md="1. 另一条新闻。",
        full_report_md="# 另一天",
        full_report_html="<h1>另一天</h1>",
        audio_path="data/output/reports/2026-03-09.mp3",
        audio_duration="5:10",
        audio_size=654321,
        article_count=5,
        generated_at=datetime(2026, 3, 9, 12, 0, 0, tzinfo=timezone.utc),
    )
    tmp_db.upsert_report(report2)

    reports = tmp_db.get_recent_reports("finland", limit=10)
    assert len(reports) == 2

    # Most recent first
    assert reports[0].date == date(2026, 3, 10)
    assert reports[0].audio_duration == "4:32"
    assert reports[0].audio_size == 543210

    assert reports[1].date == date(2026, 3, 9)
    assert reports[1].audio_duration == "5:10"
    assert reports[1].audio_size == 654321


def test_get_recent_reports_before_returns_only_prior_window(tmp_db, sample_report):
    tmp_db.upsert_report(sample_report)
    tmp_db.upsert_report(
        DailyReport(
            region="finland",
            date=date(2026, 3, 8),
            highlights_md="1. 更早的一条新闻。",
            full_report_md="# 2026-03-08",
            full_report_html="<h1>2026-03-08</h1>",
            article_count=4,
            generated_at=datetime(2026, 3, 8, 12, 0, 0, tzinfo=timezone.utc),
        )
    )
    tmp_db.upsert_report(
        DailyReport(
            region="finland",
            date=date(2026, 2, 20),
            highlights_md="1. 太早的新闻。",
            full_report_md="# 2026-02-20",
            full_report_html="<h1>2026-02-20</h1>",
            article_count=2,
            generated_at=datetime(2026, 2, 20, 12, 0, 0, tzinfo=timezone.utc),
        )
    )

    reports = tmp_db.get_recent_reports_before(
        "finland",
        before_date=date(2026, 3, 10),
        days=7,
    )

    assert [report.date for report in reports] == [date(2026, 3, 8)]
