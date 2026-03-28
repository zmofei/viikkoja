"""Guard report source links against upstream RSS/link drift."""

import json
import logging
import re
from dataclasses import dataclass, field

import feedparser
import httpx

from newsbot.collect.article import fetch_article_page_sync
from newsbot.generate.highlights import link_refs
from newsbot.models import DailyReport, RegionConfig
from newsbot.published_dedup import canonicalize_article_url

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FeedEntry:
    source_name: str
    title: str
    url: str


@dataclass(frozen=True)
class LinkDecision:
    action: str
    old_url: str
    new_url: str
    source_name: str
    title: str
    reason: str


@dataclass
class SourceLinkValidationResult:
    checked_count: int = 0
    kept_count: int = 0
    relinked_count: int = 0
    unlinked_count: int = 0
    skipped_count: int = 0
    decisions: list[LinkDecision] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.relinked_count > 0 or self.unlinked_count > 0


def validate_report_source_links(
    report: DailyReport,
    region: RegionConfig,
    *,
    client: httpx.Client | None = None,
) -> SourceLinkValidationResult:
    """Run source-link validation and rerender report content when links change."""
    result = guard_report_source_links(report, region, client=client)
    if result.changed:
        # Import lazily to avoid a module cycle.
        from newsbot.generate.report import rerender_report_content

        rerender_report_content(report, region)
    return result


def guard_report_source_links(
    report: DailyReport,
    region: RegionConfig,
    *,
    client: httpx.Client | None = None,
) -> SourceLinkValidationResult:
    """Validate and repair report source links in-place.

    Policy:
    - If the live page title still matches the stored source title, keep the link.
    - If it mismatches and there is one exact current feed match whose page title also
      matches, relink to that URL.
    - Otherwise remove the source link rather than publish a wrong destination.
    """
    if not report.categories_json:
        return SourceLinkValidationResult()

    try:
        payload = json.loads(report.categories_json)
    except json.JSONDecodeError:
        logger.warning("Invalid categories_json on %s, skipping source-link guard", report.date)
        return SourceLinkValidationResult()

    highlight_articles = payload.get("articles", [])
    all_articles = payload.get("all_articles", [])
    if not highlight_articles and not all_articles:
        return SourceLinkValidationResult()

    owns_client = client is None
    client = client or httpx.Client()
    try:
        feed_index = _load_feed_index(region, client)
        decisions = _decide_article_links(highlight_articles, all_articles, feed_index, client)
    finally:
        if owns_client:
            client.close()

    result = _summarize_decisions(tuple(decisions.values()))
    updated_highlight_articles = [
        _apply_decision(article, decisions) for article in highlight_articles
    ]
    updated_all_articles = [_apply_decision(article, decisions) for article in all_articles]

    if not result.changed:
        return result

    payload["articles"] = updated_highlight_articles
    payload["all_articles"] = updated_all_articles
    report.categories_json = json.dumps(payload, ensure_ascii=False)
    report.highlights_md = _relink_report_refs(report.highlights_md, updated_highlight_articles)
    if report.audio_brief_md:
        report.audio_brief_md = _relink_report_refs(
            report.audio_brief_md,
            updated_highlight_articles,
        )

    for decision in result.decisions:
        if decision.action == "relinked":
            logger.warning(
                "Relinked %s source URL for %r: %s -> %s",
                decision.source_name,
                decision.title,
                decision.old_url,
                decision.new_url,
            )
        elif decision.action == "unlinked":
            logger.warning(
                "Removed stale %s source URL for %r: %s",
                decision.source_name,
                decision.title,
                decision.old_url,
            )

    return result


def _summarize_decisions(decisions: tuple[LinkDecision, ...]) -> SourceLinkValidationResult:
    result = SourceLinkValidationResult()
    for decision in decisions:
        result.checked_count += 1
        if decision.action == "relinked":
            result.relinked_count += 1
            result.decisions.append(decision)
        elif decision.action == "unlinked":
            result.unlinked_count += 1
            result.decisions.append(decision)
        elif decision.action == "skipped":
            result.skipped_count += 1
        else:
            result.kept_count += 1
    return result


def _load_feed_index(
    region: RegionConfig,
    client: httpx.Client,
) -> dict[str, dict[str, list[FeedEntry]]]:
    index: dict[str, dict[str, list[FeedEntry]]] = {}
    for source in region.sources:
        try:
            resp = client.get(source.feed_url, timeout=20)
            resp.raise_for_status()
        except (httpx.HTTPError, httpx.TimeoutException) as exc:
            logger.warning("Failed to fetch %s feed for source-link guard: %s", source.name, exc)
            index[source.name] = {}
            continue

        parsed = feedparser.parse(resp.text)
        source_entries: dict[str, list[FeedEntry]] = {}
        for entry in parsed.entries:
            title = (entry.get("title") or "").strip()
            url = (entry.get("link") or "").strip()
            if not title or not url:
                continue
            normalized = _normalize_title(title)
            source_entries.setdefault(normalized, []).append(
                FeedEntry(source.name, title, url)
            )
        index[source.name] = source_entries
    return index


def _decide_article_links(
    highlight_articles: list[dict],
    all_articles: list[dict],
    feed_index: dict[str, dict[str, list[FeedEntry]]],
    client: httpx.Client,
) -> dict[tuple, LinkDecision]:
    decisions: dict[tuple, LinkDecision] = {}
    for article in _iter_unique_articles(highlight_articles, all_articles):
        key = _article_key(article)
        decisions[key] = _decide_article_link(article, feed_index, client)
    return decisions


def _iter_unique_articles(*article_lists: list[dict]):
    seen: set[tuple] = set()
    for articles in article_lists:
        for article in articles:
            key = _article_key(article)
            if key in seen:
                continue
            seen.add(key)
            yield article


def _article_key(article: dict) -> tuple:
    article_id = article.get("id")
    if article_id is not None:
        return ("id", article_id)
    return (
        "fallback",
        article.get("source_name", ""),
        article.get("title", ""),
        article.get("url", ""),
    )


def _decide_article_link(
    article: dict,
    feed_index: dict[str, dict[str, list[FeedEntry]]],
    client: httpx.Client,
) -> LinkDecision:
    url = (article.get("url") or "").strip()
    source_name = article.get("source_name", "")
    source_title = (article.get("title") or "").strip()

    if not url or not source_name.startswith("YLE") or not source_title:
        return LinkDecision("skipped", url, url, source_name, source_title, "unsupported-source")

    page = fetch_article_page_sync(url, client)
    current_title = (page.title or "").strip() if page else ""
    if not current_title:
        return LinkDecision("kept", url, url, source_name, source_title, "page-unreachable")
    if _titles_match(source_title, current_title):
        return LinkDecision("kept", url, url, source_name, source_title, "title-match")

    replacement = _find_replacement(article, feed_index, client)
    if replacement:
        return LinkDecision(
            "relinked",
            url,
            replacement.url,
            source_name,
            source_title,
            "feed-title-match",
        )

    return LinkDecision("unlinked", url, "", source_name, source_title, "no-safe-match")


def _find_replacement(
    article: dict,
    feed_index: dict[str, dict[str, list[FeedEntry]]],
    client: httpx.Client,
) -> FeedEntry | None:
    source_name = article.get("source_name", "")
    title = (article.get("title") or "").strip()
    current_url = canonicalize_article_url(article.get("url", ""))
    if not source_name or not title:
        return None

    for candidate in _candidate_entries(source_name, title, feed_index):
        if canonicalize_article_url(candidate.url) == current_url:
            continue
        page = fetch_article_page_sync(candidate.url, client)
        if page and _titles_match(title, page.title or ""):
            return candidate
    return None


def _candidate_entries(
    source_name: str,
    title: str,
    feed_index: dict[str, dict[str, list[FeedEntry]]],
) -> list[FeedEntry]:
    normalized = _normalize_title(title)
    direct = _dedupe_candidates(feed_index.get(source_name, {}).get(normalized, []))
    if len(direct) == 1:
        return direct
    if len(direct) > 1:
        return []

    family = _source_family(source_name)
    family_matches: list[FeedEntry] = []
    for current_source, source_entries in feed_index.items():
        if _source_family(current_source) != family:
            continue
        family_matches.extend(source_entries.get(normalized, []))
    return _dedupe_candidates(family_matches)


def _dedupe_candidates(entries: list[FeedEntry]) -> list[FeedEntry]:
    deduped: list[FeedEntry] = []
    seen: set[str] = set()
    for entry in entries:
        canonical = canonicalize_article_url(entry.url)
        if canonical in seen:
            continue
        seen.add(canonical)
        deduped.append(entry)
    return deduped


def _apply_decision(
    article: dict,
    decisions: dict[tuple, LinkDecision],
) -> dict:
    decision = decisions[_article_key(article)]
    updated = article.copy()

    if decision.action == "relinked":
        updated["url"] = decision.new_url
        updated["canonical_url"] = canonicalize_article_url(decision.new_url)
    elif decision.action == "unlinked":
        updated["url"] = ""
        updated["canonical_url"] = ""
    return updated


def _relink_report_refs(text: str, articles: list[dict]) -> str:
    return link_refs(_strip_linked_refs(text), articles)


def _strip_linked_refs(text: str) -> str:
    return re.sub(r"\[(\[\d+\])\]\([^)]+\)", r"\1", text)


def _titles_match(left: str, right: str) -> bool:
    return bool(left and right) and _normalize_title(left) == _normalize_title(right)


def _normalize_title(title: str) -> str:
    return re.sub(r"\W+", "", title, flags=re.UNICODE).casefold()


def _source_family(source_name: str) -> str:
    return source_name.split("(", 1)[0].split()[0].strip().casefold()
