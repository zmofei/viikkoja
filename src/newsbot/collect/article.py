"""Fetch article metadata and body text from YLE article pages."""

import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser

import httpx


@dataclass(frozen=True)
class ArticlePage:
    canonical_url: str | None
    title: str | None
    description: str | None
    content: str | None


class _HeadMetadataParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.canonical_url: str | None = None
        self.meta: dict[str, str] = {}
        self._in_title = False
        self._title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        attr_map = {key.lower(): value for key, value in attrs if key and value}
        if tag == "meta":
            name = (attr_map.get("property") or attr_map.get("name") or "").strip().lower()
            content = (attr_map.get("content") or "").strip()
            if name and content:
                self.meta[name] = content
            return

        if tag == "link":
            rel_values = {part.strip().lower() for part in (attr_map.get("rel") or "").split()}
            href = (attr_map.get("href") or "").strip()
            if "canonical" in rel_values and href:
                self.canonical_url = href
            return

        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str):
        if self._in_title:
            self._title_parts.append(data)

    @property
    def title(self) -> str | None:
        text = "".join(self._title_parts).strip()
        return text or None


async def fetch_article_page(
    url: str,
    client: httpx.AsyncClient,
) -> ArticlePage | None:
    """Fetch article metadata and body text from a YLE article URL."""
    try:
        resp = await client.get(
            url,
            follow_redirects=True,
            timeout=15,
        )
        resp.raise_for_status()
    except (httpx.HTTPError, httpx.TimeoutException):
        return None

    page = _extract_yle_article(resp.text)
    if page.canonical_url:
        return page

    return ArticlePage(
        canonical_url=str(resp.url),
        title=page.title,
        description=page.description,
        content=page.content,
    )


def fetch_article_page_sync(
    url: str,
    client: httpx.Client,
) -> ArticlePage | None:
    """Fetch article metadata and body text from a YLE article URL."""
    try:
        resp = client.get(
            url,
            follow_redirects=True,
            timeout=15,
        )
        resp.raise_for_status()
    except (httpx.HTTPError, httpx.TimeoutException):
        return None

    page = _extract_yle_article(resp.text)
    if page.canonical_url:
        return page

    return ArticlePage(
        canonical_url=str(resp.url),
        title=page.title,
        description=page.description,
        content=page.content,
    )


async def fetch_article_content(
    url: str,
    client: httpx.AsyncClient,
) -> str | None:
    """Fetch full article text from a YLE article URL."""
    page = await fetch_article_page(url, client)
    return page.content if page else None


def _extract_yle_article(html: str) -> ArticlePage:
    parser = _HeadMetadataParser()
    parser.feed(html)

    title = (
        parser.meta.get("og:title")
        or parser.meta.get("twitter:title")
        or _clean_document_title(parser.title or "")
    )
    description = (
        parser.meta.get("description")
        or parser.meta.get("og:description")
        or parser.meta.get("twitter:description")
    )

    return ArticlePage(
        canonical_url=parser.canonical_url,
        title=title or None,
        description=description or None,
        content=_extract_yle_text(html),
    )


def _clean_document_title(title: str) -> str:
    parts = [part.strip() for part in title.split("|") if part.strip()]
    if len(parts) >= 2 and parts[-1].casefold() == "yle":
        return parts[0]
    return title.strip()


def _extract_yle_text(html: str) -> str | None:
    """Pull article body from YLE __INITIAL__STATE__ JSON."""
    m = re.search(
        r"window\.__INITIAL__STATE__\s*=\s*(\{.+\})",
        html,
    )
    if not m:
        return None

    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return None

    article = data.get("pageData", {}).get("article", {})
    content_blocks = article.get("content")
    if not isinstance(content_blocks, list):
        return None

    texts = [
        block["text"]
        for block in content_blocks
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    if not texts:
        return None

    return "\n\n".join(texts)
