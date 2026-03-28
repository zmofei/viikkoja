"""Tests for research collector: link extraction, domain filtering, and crawl logic."""

import json

import pytest

from newsbot.research.models import Brief, ResearchSource
from newsbot.research.researcher import (
    _html_to_text,
    _llm_relevance_filter,
    collect_sources,
    extract_links,
    fetch_page,
    fetch_page_html,
    filter_by_domains,
)

# ── HTML → text


def test_html_to_text_strips_tags():
    html = "<p>Hello <b>world</b></p>"
    assert "Hello" in _html_to_text(html)
    assert "world" in _html_to_text(html)
    assert "<" not in _html_to_text(html)


def test_html_to_text_removes_scripts_and_styles():
    html = (
        "<script>var x = 1;</script>"
        "<style>.foo { color: red; }</style>"
        "<p>Content</p>"
    )
    text = _html_to_text(html)
    assert "var x" not in text
    assert "color" not in text
    assert "Content" in text


# ── Link extraction


SAMPLE_HTML = """\
<html>
<body>
  <a href="/fi/housing">Housing info</a>
  <a href="https://kela.fi/benefits">Benefits page</a>
  <a href="#section1">Jump to section</a>
  <a href="mailto:info@kela.fi">Email us</a>
  <a href="javascript:void(0)">Click</a>
  <a href="/documents/guide.pdf">Download PDF</a>
  <a href="/fi/healthcare">Healthcare</a>
  <a href="">Empty</a>
</body>
</html>
"""


def test_extract_links_resolves_relative_urls():
    links = extract_links(SAMPLE_HTML, "https://kela.fi/main")
    urls = [url for url, _ in links]
    assert "https://kela.fi/fi/housing" in urls
    assert "https://kela.fi/fi/healthcare" in urls


def test_extract_links_keeps_absolute_urls():
    links = extract_links(SAMPLE_HTML, "https://kela.fi/main")
    urls = [url for url, _ in links]
    assert "https://kela.fi/benefits" in urls


def test_extract_links_captures_anchor_text():
    links = extract_links(SAMPLE_HTML, "https://kela.fi/main")
    link_dict = {url: anchor for url, anchor in links}
    assert link_dict["https://kela.fi/fi/housing"] == "Housing info"
    assert link_dict["https://kela.fi/benefits"] == "Benefits page"


def test_extract_links_filters_anchors():
    links = extract_links(SAMPLE_HTML, "https://kela.fi/main")
    urls = [url for url, _ in links]
    assert not any("#" in u for u in urls)


def test_extract_links_filters_mailto():
    links = extract_links(SAMPLE_HTML, "https://kela.fi/main")
    urls = [url for url, _ in links]
    assert not any("mailto:" in u for u in urls)


def test_extract_links_filters_javascript():
    links = extract_links(SAMPLE_HTML, "https://kela.fi/main")
    urls = [url for url, _ in links]
    assert not any("javascript:" in u for u in urls)


def test_extract_links_filters_pdf():
    links = extract_links(SAMPLE_HTML, "https://kela.fi/main")
    urls = [url for url, _ in links]
    assert not any(u.endswith(".pdf") for u in urls)


def test_extract_links_deduplicates():
    html = """
    <a href="/page">Link 1</a>
    <a href="/page">Link 2</a>
    <a href="/page#section">Link 3</a>
    """
    links = extract_links(html, "https://example.com")
    urls = [url for url, _ in links]
    # /page and /page#section both resolve to https://example.com/page
    assert urls.count("https://example.com/page") == 1


def test_extract_links_empty_html():
    assert extract_links("", "https://example.com") == []


def test_extract_links_no_links():
    html = "<p>No links here</p>"
    assert extract_links(html, "https://example.com") == []


# ── Domain filtering


def test_filter_by_domains_keeps_matching():
    links = [
        ("https://kela.fi/benefits", "Benefits"),
        ("https://www.kela.fi/housing", "Housing"),
        ("https://evil.com/phish", "Phish"),
        ("https://infofinland.fi/living", "Living"),
    ]
    result = filter_by_domains(links, ["kela.fi", "infofinland.fi"], set())
    urls = [url for url, _ in result]
    assert "https://kela.fi/benefits" in urls
    assert "https://www.kela.fi/housing" in urls
    assert "https://infofinland.fi/living" in urls
    assert "https://evil.com/phish" not in urls


def test_filter_by_domains_excludes_already_scraped():
    links = [
        ("https://kela.fi/a", "A"),
        ("https://kela.fi/b", "B"),
    ]
    result = filter_by_domains(links, ["kela.fi"], {"https://kela.fi/a"})
    urls = [url for url, _ in result]
    assert "https://kela.fi/a" not in urls
    assert "https://kela.fi/b" in urls


def test_filter_by_domains_matches_subdomains():
    links = [("https://www.kela.fi/page", "Page")]
    result = filter_by_domains(links, ["kela.fi"], set())
    assert len(result) == 1


def test_filter_by_domains_empty_allowed():
    links = [("https://kela.fi/page", "Page")]
    result = filter_by_domains(links, [], set())
    assert result == []


# ── LLM relevance filter


def test_llm_relevance_filter_respects_budget(monkeypatch):
    """LLM returns more indices than budget allows — result is truncated."""
    links = [
        ("https://kela.fi/a", "Housing A"),
        ("https://kela.fi/b", "Housing B"),
        ("https://kela.fi/c", "Housing C"),
        ("https://kela.fi/d", "Housing D"),
    ]

    def fake_call(client, **kwargs):
        return json.dumps({"relevant_indices": [0, 1, 2, 3]})

    monkeypatch.setattr("newsbot.research.researcher.call_with_retry", fake_call)
    monkeypatch.setattr(
        "newsbot.research.researcher.get_client", lambda: None
    )

    result = _llm_relevance_filter(links, "housing in Finland", budget=2)
    assert len(result) == 2
    assert result[0] == links[0]
    assert result[1] == links[1]


def test_llm_relevance_filter_handles_empty_links(monkeypatch):
    result = _llm_relevance_filter([], "housing", budget=5)
    assert result == []


def test_llm_relevance_filter_handles_bad_json(monkeypatch):
    def fake_call(client, **kwargs):
        return "not json"

    monkeypatch.setattr("newsbot.research.researcher.call_with_retry", fake_call)
    monkeypatch.setattr("newsbot.research.researcher.get_client", lambda: None)

    links = [("https://kela.fi/a", "A")]
    result = _llm_relevance_filter(links, "topic", budget=5)
    assert result == []


def test_llm_relevance_filter_ignores_out_of_range_indices(monkeypatch):
    def fake_call(client, **kwargs):
        return json.dumps({"relevant_indices": [0, 99, -1]})

    monkeypatch.setattr("newsbot.research.researcher.call_with_retry", fake_call)
    monkeypatch.setattr("newsbot.research.researcher.get_client", lambda: None)

    links = [("https://kela.fi/a", "A"), ("https://kela.fi/b", "B")]
    result = _llm_relevance_filter(links, "topic", budget=10)
    assert len(result) == 1
    assert result[0] == links[0]


# ── fetch_page_html / fetch_page


@pytest.mark.anyio
async def test_fetch_page_html_returns_raw_html(monkeypatch):
    class FakeResp:
        text = "<html><body>Hello</body></html>"
        status_code = 200
        def raise_for_status(self): pass

    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def get(self, url, **kw): return FakeResp()

    monkeypatch.setattr("newsbot.research.researcher.httpx.AsyncClient", lambda **kw: FakeClient())

    html = await fetch_page_html("https://example.com")
    assert "<html>" in html
    assert "<body>" in html


@pytest.mark.anyio
async def test_fetch_page_returns_stripped_text(monkeypatch):
    class FakeResp:
        text = "<html><body><p>Hello world</p></body></html>"
        status_code = 200
        def raise_for_status(self): pass

    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def get(self, url, **kw): return FakeResp()

    monkeypatch.setattr("newsbot.research.researcher.httpx.AsyncClient", lambda **kw: FakeClient())

    text = await fetch_page("https://example.com")
    assert "Hello world" in text
    assert "<p>" not in text


@pytest.mark.anyio
async def test_fetch_page_html_returns_none_on_error(monkeypatch):
    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def get(self, url, **kw): raise ConnectionError("fail")

    monkeypatch.setattr("newsbot.research.researcher.httpx.AsyncClient", lambda **kw: FakeClient())

    result = await fetch_page_html("https://example.com")
    assert result is None


# ── collect_sources integration (with monkeypatched HTTP + LLM)


def _make_fake_html(title, body_text, links=None):
    """Build a simple HTML page with optional links."""
    link_tags = ""
    if links:
        link_tags = "\n".join(
            f'<a href="{url}">{anchor}</a>' for url, anchor in links
        )
    return f"""
    <html><head><title>{title}</title></head>
    <body>
    <h1>{title}</h1>
    <p>{body_text}</p>
    {link_tags}
    </body></html>
    """


@pytest.mark.anyio
async def test_collect_sources_seeds_only(monkeypatch):
    """Without allowed_domains, only seeds are collected."""
    seed_html = _make_fake_html("Kela Benefits", "Housing benefit info")

    async def fake_fetch_html(url, timeout=30.0):
        return seed_html

    async def fake_preflight(urls, *, strict=True):
        return []

    def fake_extract(url, content, language="fi"):
        return {
            "title": "Kela Benefits",
            "summary_zh": "住房补贴信息",
            "source_class": "primary",
        }

    monkeypatch.setattr("newsbot.research.researcher.fetch_page_html", fake_fetch_html)
    monkeypatch.setattr("newsbot.research.researcher._preflight_check", fake_preflight)
    monkeypatch.setattr("newsbot.research.researcher._extract_and_summarize", fake_extract)

    sources = await collect_sources(["https://kela.fi/benefits"])
    assert len(sources) == 1
    assert sources[0].is_seed is True
    assert sources[0].url == "https://kela.fi/benefits"


@pytest.mark.anyio
async def test_collect_sources_follows_links(monkeypatch):
    """With allowed_domains, follows relevant links from seeds."""
    seed_html = _make_fake_html(
        "Kela Main",
        "Overview",
        links=[
            ("/fi/housing", "Housing"),
            ("/fi/healthcare", "Healthcare"),
            ("https://evil.com/bad", "Bad"),
        ],
    )
    subpage_html = _make_fake_html("Housing Info", "Detailed housing info")

    html_responses = {
        "https://kela.fi/main": seed_html,
        "https://kela.fi/fi/housing": subpage_html,
        "https://kela.fi/fi/healthcare": subpage_html,
    }

    async def fake_fetch_html(url, timeout=30.0):
        return html_responses.get(url)

    async def fake_preflight(urls, *, strict=True):
        return []

    def fake_extract(url, content, language="fi"):
        return {
            "title": f"Page: {url}",
            "summary_zh": "摘要",
            "source_class": "primary",
        }

    def fake_relevance(links, topic, budget):
        # Return all links as relevant
        return links[:budget]

    monkeypatch.setattr("newsbot.research.researcher.fetch_page_html", fake_fetch_html)
    monkeypatch.setattr("newsbot.research.researcher._preflight_check", fake_preflight)
    monkeypatch.setattr("newsbot.research.researcher._extract_and_summarize", fake_extract)
    monkeypatch.setattr("newsbot.research.researcher._llm_relevance_filter", fake_relevance)
    async def _noop_sleep(_): pass
    monkeypatch.setattr("newsbot.research.researcher.asyncio.sleep", _noop_sleep)

    sources = await collect_sources(
        ["https://kela.fi/main"],
        allowed_domains=["kela.fi"],
        max_follow_pages=20,
        max_depth=1,
        topic="housing in Finland",
    )

    seed_sources = [s for s in sources if s.is_seed]
    followed_sources = [s for s in sources if not s.is_seed]
    assert len(seed_sources) == 1
    assert len(followed_sources) == 2
    followed_urls = {s.url for s in followed_sources}
    assert "https://kela.fi/fi/housing" in followed_urls
    assert "https://kela.fi/fi/healthcare" in followed_urls


@pytest.mark.anyio
async def test_collect_sources_respects_budget(monkeypatch):
    """max_follow_pages caps the number of followed pages."""
    seed_html = _make_fake_html(
        "Main",
        "Overview",
        links=[(f"/page/{i}", f"Page {i}") for i in range(10)],
    )
    subpage_html = _make_fake_html("Sub", "Detail")

    async def fake_fetch_html(url, timeout=30.0):
        if "main" in url:
            return seed_html
        return subpage_html

    async def fake_preflight(urls, *, strict=True):
        return []

    def fake_extract(url, content, language="fi"):
        return {"title": url, "summary_zh": "摘要", "source_class": "primary"}

    def fake_relevance(links, topic, budget):
        return links[:budget]

    monkeypatch.setattr("newsbot.research.researcher.fetch_page_html", fake_fetch_html)
    monkeypatch.setattr("newsbot.research.researcher._preflight_check", fake_preflight)
    monkeypatch.setattr("newsbot.research.researcher._extract_and_summarize", fake_extract)
    monkeypatch.setattr("newsbot.research.researcher._llm_relevance_filter", fake_relevance)
    async def _noop_sleep(_): pass
    monkeypatch.setattr("newsbot.research.researcher.asyncio.sleep", _noop_sleep)

    sources = await collect_sources(
        ["https://example.com/main"],
        allowed_domains=["example.com"],
        max_follow_pages=3,
        max_depth=1,
        topic="test",
    )

    followed = [s for s in sources if not s.is_seed]
    assert len(followed) == 3


@pytest.mark.anyio
async def test_collect_sources_incremental_skips_existing(monkeypatch):
    """Incremental mode skips already-collected URLs."""
    existing = [
        ResearchSource(
            url="https://kela.fi/existing",
            title="Existing",
            source_class="primary",
            is_seed=True,
        )
    ]

    fetch_calls = []

    async def fake_fetch_html(url, timeout=30.0):
        fetch_calls.append(url)
        return _make_fake_html("New", "Content")

    async def fake_preflight(urls, *, strict=True):
        return []

    def fake_extract(url, content, language="fi"):
        return {"title": url, "summary_zh": "摘要", "source_class": "primary"}

    monkeypatch.setattr("newsbot.research.researcher.fetch_page_html", fake_fetch_html)
    monkeypatch.setattr("newsbot.research.researcher._preflight_check", fake_preflight)
    monkeypatch.setattr("newsbot.research.researcher._extract_and_summarize", fake_extract)

    sources = await collect_sources(
        ["https://kela.fi/existing", "https://kela.fi/new"],
        existing_sources=existing,
    )

    assert len(sources) == 2
    # Only the new URL should have been fetched
    assert "https://kela.fi/existing" not in fetch_calls
    assert "https://kela.fi/new" in fetch_calls


@pytest.mark.anyio
async def test_collect_sources_force_rescrapes_all(monkeypatch):
    """Force mode re-scrapes even existing URLs."""
    existing = [
        ResearchSource(
            url="https://kela.fi/existing",
            title="Old",
            source_class="primary",
            is_seed=True,
        )
    ]

    fetch_calls = []

    async def fake_fetch_html(url, timeout=30.0):
        fetch_calls.append(url)
        return _make_fake_html("Page", "Content")

    async def fake_preflight(urls, *, strict=True):
        return []

    def fake_extract(url, content, language="fi"):
        return {"title": url, "summary_zh": "摘要", "source_class": "primary"}

    monkeypatch.setattr("newsbot.research.researcher.fetch_page_html", fake_fetch_html)
    monkeypatch.setattr("newsbot.research.researcher._preflight_check", fake_preflight)
    monkeypatch.setattr("newsbot.research.researcher._extract_and_summarize", fake_extract)

    sources = await collect_sources(
        ["https://kela.fi/existing"],
        existing_sources=existing,
        force=True,
    )

    assert len(sources) == 1
    assert "https://kela.fi/existing" in fetch_calls


@pytest.mark.anyio
async def test_collect_sources_seed_failure_raises(monkeypatch):
    """Seed fetch failure raises RuntimeError."""
    async def fake_fetch_html(url, timeout=30.0):
        return None

    async def fake_preflight(urls, *, strict=True):
        return []

    monkeypatch.setattr("newsbot.research.researcher.fetch_page_html", fake_fetch_html)
    monkeypatch.setattr("newsbot.research.researcher._preflight_check", fake_preflight)

    with pytest.raises(RuntimeError, match="Failed to fetch"):
        await collect_sources(["https://kela.fi/broken"])


@pytest.mark.anyio
async def test_collect_sources_followed_failure_skips_gracefully(monkeypatch):
    """Failed followed pages are skipped, not raised."""
    seed_html = _make_fake_html(
        "Main", "Overview",
        links=[("/broken", "Broken page"), ("/good", "Good page")],
    )
    good_html = _make_fake_html("Good", "Content")

    async def fake_fetch_html(url, timeout=30.0):
        if "main" in url:
            return seed_html
        if "good" in url:
            return good_html
        return None  # broken

    async def fake_preflight(urls, *, strict=True):
        return []

    def fake_extract(url, content, language="fi"):
        return {"title": url, "summary_zh": "摘要", "source_class": "primary"}

    def fake_relevance(links, topic, budget):
        return links[:budget]

    monkeypatch.setattr("newsbot.research.researcher.fetch_page_html", fake_fetch_html)
    monkeypatch.setattr("newsbot.research.researcher._preflight_check", fake_preflight)
    monkeypatch.setattr("newsbot.research.researcher._extract_and_summarize", fake_extract)
    monkeypatch.setattr("newsbot.research.researcher._llm_relevance_filter", fake_relevance)
    async def _noop_sleep(_): pass
    monkeypatch.setattr("newsbot.research.researcher.asyncio.sleep", _noop_sleep)

    sources = await collect_sources(
        ["https://example.com/main"],
        allowed_domains=["example.com"],
        max_follow_pages=10,
        max_depth=1,
        topic="test",
    )

    # Seed + one good followed page (broken one skipped)
    assert len(sources) == 2
    followed = [s for s in sources if not s.is_seed]
    assert len(followed) == 1
    assert "good" in followed[0].url


@pytest.mark.anyio
async def test_collect_sources_no_domains_skips_following(monkeypatch):
    """Empty allowed_domains means no link-following (backward compatible)."""
    seed_html = _make_fake_html(
        "Main", "Overview",
        links=[("/subpage", "Sub")],
    )

    async def fake_fetch_html(url, timeout=30.0):
        return seed_html

    async def fake_preflight(urls, *, strict=True):
        return []

    def fake_extract(url, content, language="fi"):
        return {"title": url, "summary_zh": "摘要", "source_class": "primary"}

    monkeypatch.setattr("newsbot.research.researcher.fetch_page_html", fake_fetch_html)
    monkeypatch.setattr("newsbot.research.researcher._preflight_check", fake_preflight)
    monkeypatch.setattr("newsbot.research.researcher._extract_and_summarize", fake_extract)

    sources = await collect_sources(["https://example.com/main"])
    assert len(sources) == 1
    assert sources[0].is_seed is True


# ── Model field defaults


def test_research_source_is_seed_default():
    s = ResearchSource(url="https://x.com", title="X", source_class="primary")
    assert s.is_seed is True


def test_research_source_is_seed_false():
    s = ResearchSource(
        url="https://x.com", title="X", source_class="primary", is_seed=False
    )
    assert s.is_seed is False


def test_brief_max_depth_default():
    b = Brief(topic="test")
    assert b.max_depth == 2


def test_brief_max_follow_pages_default():
    b = Brief(topic="test")
    assert b.max_follow_pages == 20
