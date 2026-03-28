"""Source collection: scrape seed URLs, follow links, extract and translate."""

import asyncio
import json
import logging
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

from newsbot.config import settings
from newsbot.llm import call_with_retry, get_client
from newsbot.research.models import ResearchSource
from newsbot.research.prompts import EXTRACT_SYSTEM, EXTRACT_USER

logger = logging.getLogger(__name__)

# ── HTML → plain text (lightweight, no heavy dependency)

_TAG_RE = re.compile(r"<script[^>]*>.*?</script>", re.DOTALL | re.IGNORECASE)
_STYLE_RE = re.compile(r"<style[^>]*>.*?</style>", re.DOTALL | re.IGNORECASE)
_HTML_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\n{3,}")


def _html_to_text(html: str) -> str:
    """Strip HTML tags to get readable text. Good enough for LLM input."""
    text = _TAG_RE.sub("", html)
    text = _STYLE_RE.sub("", text)
    text = _HTML_RE.sub(" ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&")
    text = _WS_RE.sub("\n\n", text)
    return text.strip()


# ── HTTP helpers

_REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (newsbot research)",
    "Accept-Language": "fi,en;q=0.5",
}


async def fetch_page_html(url: str, timeout: float = 30.0) -> str | None:
    """Fetch a URL and return raw HTML."""
    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=timeout,
        ) as client:
            resp = await client.get(url, headers=_REQUEST_HEADERS)
            resp.raise_for_status()
            return resp.text
    except Exception as e:
        logger.warning("Failed to fetch %s: %s", url, e)
        return None


async def fetch_page(url: str, timeout: float = 30.0) -> str | None:
    """Fetch a URL and return extracted text content."""
    html = await fetch_page_html(url, timeout)
    if html is None:
        return None
    return _html_to_text(html)


# ── Link extraction from raw HTML

_SKIP_EXTENSIONS = {
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp",
    ".zip", ".tar", ".gz", ".mp3", ".mp4", ".avi", ".mov",
}


class _LinkExtractor(HTMLParser):
    """Extract <a href> links with their anchor text from HTML."""

    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str]] = []  # (href, anchor_text)
        self._in_a = False
        self._href = ""
        self._text_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href", "")
            if href:
                self._in_a = True
                self._href = href
                self._text_parts = []

    def handle_endtag(self, tag):
        if tag == "a" and self._in_a:
            self._in_a = False
            anchor = " ".join(self._text_parts).strip()
            if self._href:
                self.links.append((self._href, anchor))

    def handle_data(self, data):
        if self._in_a:
            self._text_parts.append(data.strip())


def extract_links(html: str, base_url: str) -> list[tuple[str, str]]:
    """Extract (absolute_url, anchor_text) pairs from HTML.

    Filters out non-content links: anchors, mailto, javascript, media files.
    """
    parser = _LinkExtractor()
    parser.feed(html)

    results = []
    seen = set()
    for href, anchor in parser.links:
        # Skip non-HTTP schemes
        if href.startswith(("#", "mailto:", "javascript:", "tel:")):
            continue

        # Resolve relative URLs
        absolute = urljoin(base_url, href)

        # Strip fragments
        absolute = absolute.split("#")[0]
        if not absolute:
            continue

        # Skip file downloads
        path = urlparse(absolute).path.lower()
        if any(path.endswith(ext) for ext in _SKIP_EXTENSIONS):
            continue

        # Deduplicate
        if absolute in seen:
            continue
        seen.add(absolute)

        results.append((absolute, anchor or absolute))

    return results


def filter_by_domains(
    links: list[tuple[str, str]],
    allowed_domains: list[str],
    already_scraped: set[str],
) -> list[tuple[str, str]]:
    """Keep only links matching allowed domains, excluding already-scraped URLs."""
    filtered = []
    for url, anchor in links:
        if url in already_scraped:
            continue
        domain = urlparse(url).netloc.lower()
        if any(domain == d or domain.endswith("." + d) for d in allowed_domains):
            filtered.append((url, anchor))
    return filtered


# ── LLM relevance filter

RELEVANCE_SYSTEM = """\
You are a research assistant. Given a topic and a list of links (URL + anchor text) \
from a web page, decide which links are relevant to the topic and worth following.

Return a JSON object:
{"relevant_indices": [0, 2, 5]}

Only include indices of links that are clearly relevant to the research topic. \
Skip navigation links, privacy policies, contact pages, login pages, and \
other non-content pages. Use both the anchor text AND the URL path to judge relevance. \
Some anchor texts are vague ("click here", "lue lisää") — in those cases rely on the URL."""

RELEVANCE_USER = """\
Topic: {topic}

Links:
{links_text}"""


def _llm_relevance_filter(
    links: list[tuple[str, str]],
    topic: str,
    budget: int,
) -> list[tuple[str, str]]:
    """Use LLM to pick the most relevant links within budget."""
    if not links:
        return []

    # Format links for the LLM
    lines = []
    for i, (url, anchor) in enumerate(links):
        lines.append(f"[{i}] {anchor} — {url}")
    links_text = "\n".join(lines)

    client = get_client()
    raw = call_with_retry(
        client,
        model=settings.research_routine_model,
        messages=[
            {"role": "system", "content": RELEVANCE_SYSTEM},
            {"role": "user", "content": RELEVANCE_USER.format(
                topic=topic,
                links_text=links_text,
            )},
        ],
        temperature=0.1,
        response_format={"type": "json_object"},
    )

    try:
        data = json.loads(raw)
        indices = data.get("relevant_indices", [])
    except (json.JSONDecodeError, AttributeError):
        logger.warning("Failed to parse LLM relevance filter response")
        return []

    relevant = [links[i] for i in indices if 0 <= i < len(links)]
    # Respect budget
    return relevant[:budget]


# ── LLM extraction + translation

def _extract_and_summarize(
    url: str,
    content: str,
    language: str = "fi",
) -> dict | None:
    """Use LLM to extract key info and translate to Chinese."""
    client = get_client()
    # Truncate very long pages
    if len(content) > 15000:
        content = content[:15000] + "\n\n[...truncated]"

    raw = call_with_retry(
        client,
        model=settings.research_routine_model,
        messages=[
            {"role": "system", "content": EXTRACT_SYSTEM},
            {"role": "user", "content": EXTRACT_USER.format(
                url=url,
                language=language,
                content=content,
            )},
        ],
        temperature=0.3,
        response_format={"type": "json_object"},
    )

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Failed to parse LLM extraction for %s", url)
        return None


# ── Preflight check

async def _preflight_check(urls: list[str], *, strict: bool = True):
    """Quick reachability check. Raises on failure if strict, warns otherwise."""
    failed = []
    async with httpx.AsyncClient(
        follow_redirects=True, timeout=15.0,
    ) as client:
        for url in urls:
            try:
                resp = await client.head(url, headers={
                    "User-Agent": "Mozilla/5.0 (newsbot preflight)",
                })
                # Some sites block HEAD, fall back to GET with stream
                if resp.status_code == 405:
                    resp = await client.get(url, headers={
                        "User-Agent": "Mozilla/5.0 (newsbot preflight)",
                    })
                resp.raise_for_status()
                logger.info("  ✓ %s (%d)", url, resp.status_code)
            except Exception as e:
                if strict:
                    logger.error("  ✗ %s — %s", url, e)
                else:
                    logger.warning("  ✗ %s — %s (skipping)", url, e)
                failed.append(url)

    if failed and strict:
        raise RuntimeError(
            f"Preflight failed for {len(failed)} URL(s): "
            + ", ".join(failed)
        )
    return failed


# ── Scrape + extract a single URL into a ResearchSource

async def _scrape_url(
    url: str,
    language: str,
    *,
    is_seed: bool = True,
) -> tuple[ResearchSource | None, str | None]:
    """Scrape a URL and extract content. Returns (source, raw_html) or (None, None)."""
    html = await fetch_page_html(url)
    if not html:
        return None, None

    text = _html_to_text(html)
    if not text:
        return None, None

    result = _extract_and_summarize(url, text, language)
    if not result:
        return None, None

    source = ResearchSource(
        url=url,
        title=result.get("title", url),
        source_class=result.get("source_class", "primary"),
        language=language,
        content_text=text,
        summary_zh=result.get("summary_zh", ""),
        is_seed=is_seed,
    )
    return source, html


# ── Main collection entry point

async def collect_sources(
    seed_urls: list[str],
    language: str = "fi",
    *,
    existing_sources: list[ResearchSource] | None = None,
    allowed_domains: list[str] | None = None,
    max_follow_pages: int = 20,
    max_depth: int = 2,
    topic: str = "",
    force: bool = False,
) -> list[ResearchSource]:
    """Scrape seed URLs, follow links, and extract structured content.

    Args:
        seed_urls: Human-curated authority URLs (must all succeed).
        language: Source language code.
        existing_sources: Previously collected sources (for incremental mode).
        allowed_domains: Domains to follow links into. Empty = no link-following.
        max_follow_pages: Global cap on total followed (non-seed) pages.
        max_depth: How many levels deep to follow links.
        topic: Episode topic (used for LLM relevance filtering).
        force: If True, re-scrape everything ignoring existing sources.

    Returns:
        Complete list of sources (existing + newly collected).
    """
    # Build set of already-collected URLs for incremental mode
    already_collected: set[str] = set()
    sources: list[ResearchSource] = []
    if existing_sources and not force:
        already_collected = {s.url for s in existing_sources}
        sources = list(existing_sources)
        logger.info(
            "Incremental mode: %d existing source(s), skipping already-collected URLs",
            len(sources),
        )

    # Determine which seeds still need scraping
    new_seeds = [u for u in seed_urls if u not in already_collected]
    seed_htmls: dict[str, str] = {}  # url → raw html (for link extraction)
    if not new_seeds and not force:
        logger.info("All seed URLs already collected, checking for new follow links...")
    else:
        # Preflight: check new seed URLs are reachable
        if new_seeds:
            logger.info("Preflight check on %d new seed URL(s)...", len(new_seeds))
            await _preflight_check(new_seeds, strict=True)

        # Scrape new seed URLs
        failed = []
        for url in new_seeds:
            logger.info("Fetching seed: %s", url)
            source, html = await _scrape_url(url, language, is_seed=True)
            if not source:
                failed.append(url)
                continue
            sources.append(source)
            already_collected.add(url)
            if html:
                seed_htmls[url] = html
            logger.info(
                "  → %s (%s) — %d chars",
                source.title[:50],
                source.source_class,
                len(source.content_text or ""),
            )

        if failed:
            raise RuntimeError(
                f"Failed to fetch {len(failed)} seed URL(s): "
                + ", ".join(failed)
            )

    # ── Link-following phase
    if not allowed_domains or max_follow_pages <= 0:
        logger.info(
            "Collected %d source(s), link-following disabled",
            len(sources),
        )
        return sources

    # Count how many followed pages we already have
    existing_followed = sum(1 for s in sources if not s.is_seed)
    budget_remaining = max_follow_pages - existing_followed
    if budget_remaining <= 0:
        logger.info(
            "Follow-page budget exhausted (%d/%d), skipping link-following",
            existing_followed,
            max_follow_pages,
        )
        return sources

    logger.info(
        "Link-following: budget %d/%d, max_depth %d, domains: %s",
        budget_remaining,
        max_follow_pages,
        max_depth,
        ", ".join(allowed_domains),
    )

    # Fetch HTML from existing seed pages we didn't just scrape (for link extraction)
    for s in sources:
        if s.is_seed and s.url not in seed_htmls:
            html = await fetch_page_html(s.url)
            if html:
                seed_htmls[s.url] = html

    # Pages from the previous depth level (start with seeds)
    prev_level_htmls = dict(seed_htmls)

    for depth in range(1, max_depth + 1):
        if budget_remaining <= 0:
            logger.info("Budget exhausted, stopping at depth %d", depth)
            break

        if not prev_level_htmls:
            logger.info("No pages at depth %d to extract links from", depth - 1)
            break

        # Extract all links from previous level's pages
        all_links: list[tuple[str, str]] = []
        for page_url, html in prev_level_htmls.items():
            page_links = extract_links(html, page_url)
            all_links.extend(page_links)

        # Domain filter + dedup against already-collected
        candidates = filter_by_domains(all_links, allowed_domains, already_collected)
        if not candidates:
            logger.info("Depth %d: no new candidate links", depth)
            break

        logger.info(
            "Depth %d: %d candidate link(s) after domain filter",
            depth,
            len(candidates),
        )

        # LLM relevance filter
        relevant = _llm_relevance_filter(candidates, topic, budget_remaining)
        if not relevant:
            logger.info("Depth %d: LLM found no relevant links", depth)
            break

        logger.info(
            "Depth %d: %d relevant link(s) to follow",
            depth,
            len(relevant),
        )

        # Soft preflight on followed links (non-strict)
        urls_to_follow = [url for url, _ in relevant]
        preflight_failed = await _preflight_check(urls_to_follow, strict=False)
        failed_set = set(preflight_failed)

        # Scrape each followed page
        current_level_htmls: dict[str, str] = {}
        for url, anchor in relevant:
            if url in failed_set:
                continue
            if budget_remaining <= 0:
                break

            logger.info("  Following (depth %d): %s", depth, url)
            # Small delay to avoid rate limiting
            await asyncio.sleep(0.5)

            source, html = await _scrape_url(url, language, is_seed=False)
            if not source:
                logger.warning("  ✗ Failed to extract: %s", url)
                continue

            source.notes = f"Followed from depth {depth}, anchor: {anchor[:80]}"
            sources.append(source)
            already_collected.add(url)
            budget_remaining -= 1
            if html:
                current_level_htmls[url] = html

            logger.info(
                "  → %s — %d chars (budget: %d left)",
                source.title[:50],
                len(source.content_text or ""),
                budget_remaining,
            )

        # Next depth level uses pages scraped at this level
        prev_level_htmls = current_level_htmls

    followed_count = sum(1 for s in sources if not s.is_seed)
    logger.info(
        "Collection complete: %d source(s) total (%d seeds, %d followed)",
        len(sources),
        len(sources) - followed_count,
        followed_count,
    )
    return sources
