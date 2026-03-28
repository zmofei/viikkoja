from datetime import date, datetime, timezone

import pytest

from newsbot.db import Database
from tests.factories import make_daily_report


@pytest.fixture
def tmp_db(tmp_path):
    """Fresh database on a temp file, auto-cleaned."""
    with Database(tmp_path / "test.db") as db:
        yield db


@pytest.fixture
def sample_report():
    """DailyReport with realistic Chinese highlights and audio metadata."""
    return make_daily_report()


@pytest.fixture
def sample_report_no_audio():
    """DailyReport without audio metadata (simulates pre-audio-generation state)."""
    return make_daily_report(
        date=date(2026, 3, 11),
        highlights_md="1. **测试新闻标题**，简短摘要。",
        audio_brief_md=None,
        full_report_md="# 芬兰日报 2026-03-11\n\n无音频报告。",
        full_report_html="<h1>芬兰日报 2026-03-11</h1><p>无音频报告。</p>",
        audio_path=None,
        audio_duration=None,
        audio_size=None,
        categories_json=None,
        article_count=3,
        generated_at=datetime(2026, 3, 11, 12, 0, 0, tzinfo=timezone.utc),
    )


@pytest.fixture
def db_with_report(tmp_db, sample_report):
    """Database with one report inserted (with audio metadata)."""
    tmp_db.upsert_report(sample_report)
    return tmp_db, sample_report
