from datetime import date

from newsbot.published_dedup import (
    PublishedDedupStore,
    canonicalize_article_url,
    normalize_idiom_expression,
)


def test_canonicalize_article_url_strips_query_and_fragment():
    url = "https://yle.fi/a/74-20214408?origin=rss#section"
    assert canonicalize_article_url(url) == "https://yle.fi/a/74-20214408"


def test_filter_recent_excludes_recently_published(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_published(
            "finland",
            date(2026, 3, 10),
            [
                {
                    "url": "https://yle.fi/a/74-20214408?origin=rss",
                    "title": "A",
                    "source_name": "YLE",
                }
            ],
        )

        articles, removed = store.filter_recent(
            "finland",
            [
                {
                    "url": "https://yle.fi/a/74-20214408?origin=rss",
                    "title": "B",
                    "source_name": "YLE",
                }
            ],
            date(2026, 3, 12),
            7,
        )

        assert articles == []
        assert removed == 1


def test_filter_recent_allows_old_articles_outside_window(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_published(
            "finland",
            date(2026, 3, 1),
            [
                {
                    "url": "https://yle.fi/a/74-20214408?origin=rss",
                    "title": "A",
                    "source_name": "YLE",
                }
            ],
        )

        articles, removed = store.filter_recent(
            "finland",
            [
                {
                    "url": "https://yle.fi/a/74-20214408?origin=rss",
                    "title": "B",
                    "source_name": "YLE",
                }
            ],
            date(2026, 3, 12),
            7,
        )

        assert len(articles) == 1
        assert removed == 0


def test_record_published_upserts_latest_date(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        url = "https://yle.fi/a/74-20214408?origin=rss"
        store.record_published("finland", date(2026, 3, 1), [{"url": url, "title": "A"}])
        store.record_published("finland", date(2026, 3, 12), [{"url": url, "title": "B"}])

        row = store.conn.execute(
            "SELECT published_date, title FROM published_articles "
            "WHERE region = ? AND canonical_url = ?",
            ("finland", "https://yle.fi/a/74-20214408"),
        ).fetchone()
        assert row["published_date"] == "2026-03-12"
        assert row["title"] == "B"


def test_purge_old_entries_removes_stale_rows(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_published("finland", date(2026, 3, 1), [{"url": "https://yle.fi/a/74-1"}])
        store.record_published("finland", date(2026, 3, 10), [{"url": "https://yle.fi/a/74-2"}])

        removed = store.purge_old_entries(date(2026, 3, 12), 7)

        assert removed == 1
        rows = store.conn.execute(
            "SELECT canonical_url FROM published_articles ORDER BY canonical_url"
        ).fetchall()
        assert [row[0] for row in rows] == ["https://yle.fi/a/74-2"]


def test_normalize_idiom_expression_collapses_whitespace_and_case():
    assert normalize_idiom_expression("  Se   ON   siinä ") == "se on siinä"


def test_get_recent_idioms_returns_recent_values(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_idiom(
            "finland",
            date(2026, 3, 10),
            {"expression": "Se on siinä", "meaning_zh": "搞定了"},
        )
        store.record_idiom(
            "finland",
            date(2026, 3, 12),
            {"expression": "Mennä pieleen", "meaning_zh": "搞砸"},
        )

        recent = store.get_recent_idioms("finland", date(2026, 3, 12), 7)

        assert recent == ["Mennä pieleen", "Se on siinä"]


def test_is_idiom_recent_respects_window(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_idiom(
            "finland",
            date(2026, 3, 10),
            {"expression": "Se on siinä", "meaning_zh": "搞定了"},
        )

        assert store.is_idiom_recent("finland", "se on siinä", date(2026, 3, 12), 30)
        assert not store.is_idiom_recent("finland", "se on siinä", date(2026, 4, 20), 30)


def test_record_idiom_upserts_latest_date(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_idiom(
            "finland",
            date(2026, 3, 1),
            {"expression": "Se on siinä", "meaning_zh": "好了"},
        )
        store.record_idiom(
            "finland",
            date(2026, 3, 12),
            {"expression": " se ON siinä ", "meaning_zh": "搞定了"},
        )

        row = store.conn.execute(
            "SELECT expression, published_date, meaning_zh FROM published_idioms "
            "WHERE region = ? AND expression_norm = ?",
            ("finland", "se on siinä"),
        ).fetchone()
        assert row["expression"] == "se ON siinä"
        assert row["published_date"] == "2026-03-12"
        assert row["meaning_zh"] == "搞定了"


def test_purge_old_idioms_removes_stale_rows(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_idiom(
            "finland",
            date(2026, 3, 1),
            {"expression": "Se on siinä", "meaning_zh": "好了"},
        )
        store.record_idiom(
            "finland",
            date(2026, 3, 10),
            {"expression": "Mennä pieleen", "meaning_zh": "搞砸"},
        )

        removed = store.purge_old_idioms(date(2026, 3, 12), 7)

        assert removed == 1
        rows = store.conn.execute(
            "SELECT expression_norm FROM published_idioms ORDER BY expression_norm"
        ).fetchall()
        assert [row[0] for row in rows] == ["mennä pieleen"]


# ── Weekly article tests


def _make_article(**overrides) -> dict:
    """Build a minimal article dict matching get_top_articles() output."""
    base = {
        "source_name": "YLE",
        "title": "Test Article",
        "url": "https://yle.fi/a/74-100",
        "description": "Short summary",
        "content": "Full body text of the article.",
        "published_at": "2026-03-10T08:00:00Z",
        "fetched_at": "2026-03-10T09:00:00Z",
        "guid": "yle-74-100",
        "score": 8.5,
        "category": "科技",
        "title_zh": "测试文章",
        "summary_zh": "这是一篇测试文章的摘要。",
        "sentiment": "neutral",
    }
    base.update(overrides)
    return base


def test_record_weekly_article_stores_fields(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        article = _make_article()
        store.record_weekly_article("finland", date(2026, 3, 10), article)

        row = store.conn.execute(
            "SELECT * FROM weekly_articles WHERE region = ? AND guid = ?",
            ("finland", "yle-74-100"),
        ).fetchone()
        assert row is not None
        assert row["title"] == "Test Article"
        assert row["title_zh"] == "测试文章"
        assert row["score"] == 8.5
        assert row["category"] == "科技"
        assert row["report_date"] == "2026-03-10"
        assert row["content"] == "Full body text of the article."
        assert row["canonical_url"] == "https://yle.fi/a/74-100"


def test_record_weekly_article_upserts_on_duplicate_guid(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_weekly_article(
            "finland", date(2026, 3, 10), _make_article(score=7.0, title_zh="旧标题")
        )
        store.record_weekly_article(
            "finland", date(2026, 3, 11), _make_article(score=9.0, title_zh="新标题")
        )

        rows = store.conn.execute(
            "SELECT * FROM weekly_articles WHERE region = ? AND guid = ?",
            ("finland", "yle-74-100"),
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["score"] == 9.0
        assert rows[0]["title_zh"] == "新标题"
        assert rows[0]["report_date"] == "2026-03-11"


def test_get_weekly_articles_filters_by_date_and_score(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        # High score, within window
        store.record_weekly_article(
            "finland",
            date(2026, 3, 10),
            _make_article(guid="a1", score=8.0),
        )
        # Low score, within window — should be excluded by min_score
        store.record_weekly_article(
            "finland",
            date(2026, 3, 10),
            _make_article(guid="a2", score=3.0),
        )
        # High score, outside window — should be excluded by date
        store.record_weekly_article(
            "finland",
            date(2026, 3, 1),
            _make_article(guid="a3", score=9.0),
        )

        results = store.get_weekly_articles("finland", date(2026, 3, 12), days=7, min_score=5.0)

        assert len(results) == 1
        assert results[0]["guid"] == "a1"


def test_purge_old_weekly_articles_removes_stale_rows(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_weekly_article("finland", date(2026, 2, 1), _make_article(guid="old"))
        store.record_weekly_article("finland", date(2026, 3, 10), _make_article(guid="recent"))

        removed = store.purge_old_weekly_articles(date(2026, 3, 12), keep_days=30)

        assert removed == 1
        rows = store.conn.execute("SELECT guid FROM weekly_articles").fetchall()
        assert [row[0] for row in rows] == ["recent"]


# ── Weekly highlights tests


def test_record_weekly_highlight_stores_fields(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_weekly_highlight("finland", date(2026, 3, 10), "# Highlights\n...", 12)

        row = store.conn.execute(
            "SELECT * FROM weekly_highlights WHERE region = ? AND report_date = ?",
            ("finland", "2026-03-10"),
        ).fetchone()
        assert row is not None
        assert row["highlights_md"] == "# Highlights\n..."
        assert row["article_count"] == 12


def test_record_weekly_highlight_upserts_on_duplicate_date(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_weekly_highlight("finland", date(2026, 3, 10), "v1", 5)
        store.record_weekly_highlight("finland", date(2026, 3, 10), "v2", 8)

        rows = store.conn.execute(
            "SELECT * FROM weekly_highlights WHERE region = ? AND report_date = ?",
            ("finland", "2026-03-10"),
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["highlights_md"] == "v2"
        assert rows[0]["article_count"] == 8


def test_get_weekly_highlights_returns_ordered_by_date(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_weekly_highlight("finland", date(2026, 3, 12), "day3", 4)
        store.record_weekly_highlight("finland", date(2026, 3, 10), "day1", 6)
        store.record_weekly_highlight("finland", date(2026, 3, 11), "day2", 5)
        # Outside window
        store.record_weekly_highlight("finland", date(2026, 3, 1), "old", 3)

        results = store.get_weekly_highlights("finland", date(2026, 3, 12), days=7)

        assert len(results) == 3
        assert [r["highlights_md"] for r in results] == ["day1", "day2", "day3"]


def test_purge_old_weekly_highlights_removes_stale_rows(tmp_path):
    with PublishedDedupStore(tmp_path / "published_dedup.db") as store:
        store.record_weekly_highlight("finland", date(2026, 2, 1), "old", 3)
        store.record_weekly_highlight("finland", date(2026, 3, 10), "recent", 5)

        removed = store.purge_old_weekly_highlights(date(2026, 3, 12), keep_days=30)

        assert removed == 1
        rows = store.conn.execute("SELECT highlights_md FROM weekly_highlights").fetchall()
        assert [row[0] for row in rows] == ["recent"]
