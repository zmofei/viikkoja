from datetime import date, datetime, timezone

from newsbot.models import DailyReport


def test_daily_report_audio_fields_optional():
    """audio_duration and audio_size default to None when not provided."""
    report = DailyReport(
        region="finland",
        date=date(2026, 3, 10),
        highlights_md="1. 测试",
        full_report_md="# 测试",
        full_report_html="<h1>测试</h1>",
        article_count=1,
        generated_at=datetime(2026, 3, 10, 12, 0, 0, tzinfo=timezone.utc),
    )
    assert report.audio_duration is None
    assert report.audio_size is None
    assert report.audio_path is None
    assert report.audio_brief_md is None
    assert report.categories_json is None


def test_daily_report_audio_fields_populated():
    """audio_duration and audio_size store values correctly."""
    report = DailyReport(
        region="finland",
        date=date(2026, 3, 10),
        highlights_md="1. 测试",
        full_report_md="# 测试",
        full_report_html="<h1>测试</h1>",
        audio_path="/path/to/audio.mp3",
        audio_duration="4:30",
        audio_size=123456,
        article_count=1,
        generated_at=datetime(2026, 3, 10, 12, 0, 0, tzinfo=timezone.utc),
    )
    assert report.audio_duration == "4:30"
    assert report.audio_size == 123456
    assert report.audio_path == "/path/to/audio.mp3"


def test_daily_report_audio_fields_types():
    """Optional DailyReport fields expose the expected defaults."""
    fields = DailyReport.model_fields
    assert "audio_brief_md" in fields
    assert "audio_duration" in fields
    assert "audio_size" in fields
    assert "categories_json" in fields
    assert fields["audio_brief_md"].default is None
    assert fields["audio_duration"].default is None
    assert fields["audio_size"].default is None
    assert fields["categories_json"].default is None
