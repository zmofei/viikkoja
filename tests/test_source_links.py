import json
from datetime import date, datetime, timezone

from newsbot.collect.article import ArticlePage
from newsbot.models import DailyReport
from newsbot.validate import source_links as source_links_module
from tests.factories import make_region_config, make_source


class FakeResponse:
    def __init__(self, text: str, url: str = "https://example.com", status_code: int = 200):
        self.text = text
        self.url = url
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeClient:
    def __init__(self, feed_xml: str):
        self.feed_xml = feed_xml

    def get(self, url: str, **kwargs):
        return FakeResponse(self.feed_xml, url=url)

    def close(self):
        return None


def _make_report(*, url: str, title: str, title_zh: str, highlights_md: str) -> DailyReport:
    payload = {
        "articles": [
            {
                "id": 1,
                "source_name": "YLE",
                "title": title,
                "title_zh": title_zh,
                "summary_zh": "摘要",
                "url": url,
                "score": 8.5,
                "category": "政治与政府",
            }
        ],
        "all_articles": [
            {
                "id": 1,
                "source_name": "YLE",
                "title": title,
                "title_zh": title_zh,
                "summary_zh": "摘要",
                "url": url,
                "score": 8.5,
                "category": "政治与政府",
            }
        ],
    }
    return DailyReport(
        region="finland",
        date=date(2026, 3, 19),
        highlights_md=highlights_md,
        audio_brief_md=highlights_md,
        full_report_md="# placeholder",
        full_report_html='<div class="hero"><img src="https://example.com/hero.jpg"></div>',
        idiom_json=None,
        categories_json=json.dumps(payload, ensure_ascii=False),
        article_count=1,
        generated_at=datetime(2026, 3, 19, 12, 0, tzinfo=timezone.utc),
    )


def test_validate_report_source_links_relinks_when_live_feed_match_is_safe(monkeypatch):
    old_url = "https://yle.fi/a/74-old?origin=rss"
    new_url = "https://yle.fi/a/74-new?origin=rss"
    region = make_region_config(
        sources=[make_source(name="YLE", feed_url="https://example.com/feed.xml")]
    )
    report = _make_report(
        url=old_url,
        title="欧盟简化企业设立程序",
        title_zh="欧盟简化企业设立程序",
        highlights_md=f"1. **欧盟简化企业设立程序** [[1]]({old_url})\n摘要",
    )

    page_map = {
        old_url: ArticlePage(
            canonical_url=old_url,
            title="Israel tappoi kolme Iranin johtajaa",
            description=None,
            content=None,
        ),
        new_url: ArticlePage(
            canonical_url=new_url,
            title="欧盟简化企业设立程序",
            description=None,
            content=None,
        ),
    }

    monkeypatch.setattr(
        source_links_module,
        "fetch_article_page_sync",
        lambda url, client: page_map.get(url),
    )

    result = source_links_module.validate_report_source_links(
        report,
        region,
        client=FakeClient(
            f"""
            <rss><channel>
              <item>
                <title>欧盟简化企业设立程序</title>
                <link>{new_url}</link>
              </item>
            </channel></rss>
            """
        ),
    )

    data = json.loads(report.categories_json)
    assert result.relinked_count == 1
    assert result.unlinked_count == 0
    assert data["articles"][0]["url"] == new_url
    assert data["all_articles"][0]["url"] == new_url
    assert new_url in report.highlights_md
    assert old_url not in report.highlights_md
    assert new_url in report.full_report_html


def test_validate_report_source_links_unlinks_when_no_safe_replacement_exists(monkeypatch):
    old_url = "https://yle.fi/a/74-old?origin=rss"
    region = make_region_config(
        sources=[make_source(name="YLE", feed_url="https://example.com/feed.xml")]
    )
    report = _make_report(
        url=old_url,
        title="赫尔辛基救护车队前往乌克兰",
        title_zh="赫尔辛基救护车队前往乌克兰",
        highlights_md=f"1. **赫尔辛基救护车队前往乌克兰** [[1]]({old_url})\n摘要",
    )

    monkeypatch.setattr(
        source_links_module,
        "fetch_article_page_sync",
        lambda url, client: ArticlePage(
            canonical_url=url,
            title="Teneriffalle julistettiin hätätila",
            description=None,
            content=None,
        ),
    )

    result = source_links_module.validate_report_source_links(
        report,
        region,
        client=FakeClient("<rss><channel></channel></rss>"),
    )

    data = json.loads(report.categories_json)
    assert result.relinked_count == 0
    assert result.unlinked_count == 1
    assert data["articles"][0]["url"] == ""
    assert data["all_articles"][0]["url"] == ""
    assert "[1]" not in report.highlights_md
    assert "[[1]](" not in report.highlights_md
    assert 'href=""' not in report.full_report_html
    assert "赫尔辛基救护车队前往乌克兰" in report.full_report_html
