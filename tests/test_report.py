import asyncio
from datetime import date, datetime

from newsbot.generate import report as report_module
from tests.factories import make_region_config, make_report_article


class FakeDB:
    def __init__(self, articles: list[dict]):
        self.articles = articles
        self.inserted_report = None

    def get_top_articles(self, region: str, since: datetime, min_score: float) -> list[dict]:
        return [article.copy() for article in self.articles]

    def get_all_articles(self, region: str, since: datetime, limit: int = 20) -> list[dict]:
        return [article.copy() for article in self.articles]

    def get_report(self, region, report_date):
        return None

    def upsert_report(self, report):
        self.inserted_report = report
        return 1


class FakeTemplate:
    def __init__(self, name: str):
        self.name = name
        self.calls: list[dict] = []

    def render(self, **kwargs) -> str:
        self.calls.append(kwargs)
        return f"{self.name}:{kwargs['article_count']}"


class FakeTemplateEnv:
    def __init__(self):
        self.templates: dict[str, FakeTemplate] = {}

    def get_template(self, name: str) -> FakeTemplate:
        if name not in self.templates:
            self.templates[name] = FakeTemplate(name)
        return self.templates[name]


class FakeDedupStore:
    last_instance = None

    def __init__(self, _path):
        self.recorded_published = []
        self.weekly_articles = []
        self.weekly_highlight = None
        FakeDedupStore.last_instance = self

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def purge_same_day(self, region: str, report_date: date) -> int:
        return 0

    def filter_recent(self, region: str, articles: list[dict], report_date: date, keep_days: int):
        return articles, 0

    def get_recent_idioms(self, region: str, report_date: date, keep_days: int) -> list[str]:
        return []

    def record_published(self, region: str, report_date: date, articles: list[dict]):
        self.recorded_published = [article["id"] for article in articles]

    def purge_old_entries(self, report_date: date, keep_days: int) -> int:
        return 0

    def record_idiom(self, region: str, report_date: date, idiom: dict | None):
        return None

    def purge_old_idioms(self, report_date: date, keep_days: int) -> int:
        return 0

    def record_weekly_article(self, region: str, report_date: date, article: dict):
        self.weekly_articles.append(article["id"])

    def record_weekly_highlight(
        self, region: str, report_date: date, highlights_md: str, article_count: int
    ):
        self.weekly_highlight = {"highlights_md": highlights_md, "article_count": article_count}

    def purge_old_weekly_articles(self, report_date: date, keep_days: int) -> int:
        return 0

    def purge_old_weekly_highlights(self, report_date: date, keep_days: int) -> int:
        return 0


def test_selection_policy_uses_broader_display_caps_from_settings():
    policy = report_module._selection_policy()

    assert policy.max_display_items == 20
    assert policy.max_per_source == 8
    assert policy.max_per_source_family == 20
    assert policy.max_highlights == 6


def test_build_article_groups_orders_by_region_category_and_keeps_rank_numbers():
    articles = [
        make_report_article(article_id=1, category="科技"),
        make_report_article(article_id=2, category="政治与政府"),
        make_report_article(article_id=3, category="科技"),
        make_report_article(article_id=4, category=""),
    ]

    groups = report_module._build_article_groups(
        articles,
        ["政治与政府", "经济与商业", "科技"],
    )

    assert [group["name"] for group in groups] == ["政治与政府", "科技", "其他"]
    assert [article["display_index"] for article in groups[0]["articles"]] == [2]
    assert [article["display_index"] for article in groups[1]["articles"]] == [1, 3]
    assert [article["display_index"] for article in groups[2]["articles"]] == [4]


def test_generate_report_records_only_articles_rendered_in_categories(monkeypatch):
    db = FakeDB(
        [
            make_report_article(article_id=1, score=9.9, category="科技"),
            make_report_article(article_id=2, score=9.8, category="经济与商业"),
            make_report_article(article_id=3, score=9.7, category="科技"),
            make_report_article(article_id=4, score=9.6, category="经济与商业"),
            make_report_article(article_id=5, score=9.5, category="经济与商业"),
        ]
    )
    region = make_region_config(
        categories=["经济与商业", "科技"],
    )

    monkeypatch.setattr(report_module, "PublishedDedupStore", FakeDedupStore)
    monkeypatch.setattr(
        report_module,
        "generate_validated_highlights",
        lambda articles, count, region_slug="": "1. 要点 [1]",
    )
    monkeypatch.setattr(
        report_module,
        "generate_validated_audio_brief",
        lambda articles, count, region_slug="": "1. 音频提纲 [1]",
    )
    monkeypatch.setattr(report_module, "link_refs", lambda highlights_md, articles: highlights_md)
    monkeypatch.setattr(
        report_module,
        "generate_idiom",
        lambda region_slug, report_date, recent: None,
    )
    template_env = FakeTemplateEnv()
    monkeypatch.setattr(report_module, "get_template_env", lambda: template_env)
    monkeypatch.setattr(report_module, "_fetch_hero_image", lambda: "")

    report = asyncio.run(report_module.generate_report(db, region, date(2026, 3, 14)))

    assert report is not None
    assert report.article_count == 5
    assert report.audio_brief_md == "1. 音频提纲 [1]"
    assert report.categories_json is not None
    assert db.inserted_report is report
    assert FakeDedupStore.last_instance.recorded_published == [1, 2, 3, 4, 5]
    assert FakeDedupStore.last_instance.weekly_articles == [1, 2, 3, 4, 5]
    assert FakeDedupStore.last_instance.weekly_highlight == {
        "highlights_md": "1. 要点 [1]",
        "article_count": 5,
    }
    html_kwargs = template_env.templates["report.html.j2"].calls[0]
    assert "audio_hosts_label" in html_kwargs
    assert [group["name"] for group in html_kwargs["article_groups"]] == [
        "经济与商业",
        "科技",
    ]
    assert [
        article["display_index"]
        for article in html_kwargs["article_groups"][0]["articles"]
    ] == [2, 4, 5]
