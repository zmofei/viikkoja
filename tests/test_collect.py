import pytest

from newsbot.collect import article as article_module
from newsbot.collect import rss as rss_module
from newsbot.collect.article import fetch_article_content, fetch_article_page
from newsbot.collect.rss import RSSCollector
from tests.factories import make_source
from tests.fakes import FakeAsyncClient, FakeAsyncResponse, RecordingArticleDB
from tests.fixture_loader import read_fixture_text


@pytest.mark.anyio
async def test_fetch_article_content_extracts_text_from_fixture():
    article_url = "https://yle.fi/a/74-20000001"
    client = FakeAsyncClient(
        {
            article_url: FakeAsyncResponse(
                article_url,
                text=read_fixture_text("article", "yle_article.html"),
            )
        }
    )

    text = await fetch_article_content(article_url, client)

    assert text == "Ensimmäinen kappale.\n\nToinen kappale."


@pytest.mark.anyio
async def test_fetch_article_page_extracts_metadata_and_content():
    article_url = "https://yle.fi/a/74-20215920?origin=rss"
    client = FakeAsyncClient(
        {
            article_url: FakeAsyncResponse(
                article_url,
                text=read_fixture_text("article", "yle_article_with_meta.html"),
            )
        }
    )

    page = await fetch_article_page(article_url, client)

    assert page is not None
    assert page.canonical_url == "https://yle.fi/a/74-20215920"
    assert (
        page.title
        == "Israel tappoi kolme Iranin johtajaa ja se voi vaikeuttaa neuvotteluja "
        "rauhasta, arvioi tutkija"
    )
    assert (
        page.description
        == "Parin päivän sisällä Israel on tappanut kolme Iranin korkeaa johtajaa."
    )
    assert page.content == "Ensimmäinen kappale.\n\nToinen kappale."


@pytest.mark.anyio
async def test_fetch_article_content_returns_none_on_http_error():
    article_url = "https://yle.fi/a/74-20000001"
    client = FakeAsyncClient({article_url: FakeAsyncResponse(article_url, status_code=503)})

    text = await fetch_article_content(article_url, client)

    assert text is None


def test_extract_yle_text_returns_none_when_initial_state_is_missing():
    assert article_module._extract_yle_text("<html><body>no script</body></html>") is None


@pytest.mark.anyio
async def test_rss_collector_fetch_uses_fixture_feed_and_article_html(monkeypatch):
    feed_url = "https://example.com/rss.xml"
    article_url = "https://yle.fi/a/74-20000001"
    client = FakeAsyncClient(
        {
            feed_url: FakeAsyncResponse(feed_url, text=read_fixture_text("rss", "yle_feed.xml")),
            article_url: FakeAsyncResponse(
                article_url,
                text=read_fixture_text("article", "yle_article.html"),
            ),
        }
    )
    db = RecordingArticleDB()

    monkeypatch.setattr(rss_module.httpx, "AsyncClient", lambda timeout=30: client)

    articles = await RSSCollector(db).fetch(make_source(feed_url=feed_url))

    assert len(articles) == 1
    assert articles[0].id == 1
    assert articles[0].title == "Hallitus julkaisi uuden budjetin"
    assert articles[0].description == "Budjettiesitys etenee eduskuntaan."
    assert articles[0].guid == "yle-1"
    assert articles[0].content == "Ensimmäinen kappale.\n\nToinen kappale."
    assert db.inserted[0].url == article_url
    assert [request["url"] for request in client.requests] == [feed_url, article_url]


@pytest.mark.anyio
async def test_rss_collector_skips_duplicate_articles(monkeypatch):
    feed_url = "https://example.com/rss.xml"
    article_url = "https://yle.fi/a/74-20000001"
    client = FakeAsyncClient(
        {
            feed_url: FakeAsyncResponse(feed_url, text=read_fixture_text("rss", "yle_feed.xml")),
            article_url: FakeAsyncResponse(
                article_url,
                text=read_fixture_text("article", "yle_article.html"),
            ),
        }
    )
    db = RecordingArticleDB(duplicate_guids={"yle-1"})

    monkeypatch.setattr(rss_module.httpx, "AsyncClient", lambda timeout=30: client)

    articles = await RSSCollector(db).fetch(make_source(feed_url=feed_url))

    assert articles == []
    assert len(db.inserted) == 1
    assert db.inserted[0].guid == "yle-1"


@pytest.mark.anyio
async def test_rss_collector_prefers_rss_title_when_page_title_mismatches(monkeypatch):
    feed_url = "https://example.com/rss-mismatch.xml"
    article_url = "https://yle.fi/a/74-20215920?origin=rss"
    client = FakeAsyncClient(
        {
            feed_url: FakeAsyncResponse(
                feed_url,
                text=read_fixture_text("rss", "yle_feed_mismatch.xml"),
            ),
            article_url: FakeAsyncResponse(
                article_url,
                text=read_fixture_text("article", "yle_article_with_meta.html"),
            ),
        }
    )
    db = RecordingArticleDB()

    monkeypatch.setattr(rss_module.httpx, "AsyncClient", lambda timeout=30: client)

    articles = await RSSCollector(db).fetch(make_source(feed_url=feed_url))

    assert len(articles) == 1
    # On title mismatch, prefer RSS title (URL may have drifted)
    assert (
        articles[0].title
        == "EU haluaa helpottaa koko unionissa toimivan yrityksen perustamista"
    )
    assert articles[0].url == "https://yle.fi/a/74-20215920"
    # On title mismatch, prefer page description (from the actual page)
    assert (
        articles[0].description
        == "Parin päivän sisällä Israel on tappanut kolme Iranin korkeaa johtajaa."
    )
    assert articles[0].content == "Ensimmäinen kappale.\n\nToinen kappale."
