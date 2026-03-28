import logging
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from time import mktime

import feedparser
import httpx

from newsbot.collect.article import fetch_article_page
from newsbot.collect.base import Collector
from newsbot.db import Database
from newsbot.models import RawArticle, Source

logger = logging.getLogger(__name__)


class RSSCollector(Collector):
    def __init__(self, db: Database):
        self.db = db

    async def fetch(self, source: Source) -> list[RawArticle]:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(source.feed_url)
            resp.raise_for_status()

            feed = feedparser.parse(resp.text)
            now = datetime.now(timezone.utc)
            cutoff = now - timedelta(hours=24)
            new_articles: list[RawArticle] = []

            for entry in feed.entries:
                guid = entry.get("id") or entry.get("link", "")
                if not guid:
                    continue

                published_at = _parse_date(entry) or now
                if published_at < cutoff:
                    continue

                url = entry.get("link", "")
                rss_title = entry.get("title", "").strip()
                rss_description = _clean_description(entry)
                page = await fetch_article_page(url, client)

                page_title = page.title if page else ""
                title_mismatch = bool(
                    rss_title and page_title and not _titles_match(rss_title, page_title)
                )
                if title_mismatch:
                    logger.warning(
                        "RSS/page title mismatch for %s: rss=%r page=%r",
                        url,
                        rss_title,
                        page_title,
                    )

                article = RawArticle(
                    source_name=source.name,
                    region=source.region,
                    title=rss_title if title_mismatch else (page_title or rss_title),
                    url=(page.canonical_url if page else "") or url,
                    description=_select_description(
                        rss_description,
                        page.description if page else None,
                        title_mismatch,
                    ),
                    content=page.content if page else None,
                    published_at=published_at,
                    fetched_at=now,
                    guid=guid,
                )

                article_id = self.db.insert_article(article)
                if article_id is not None:
                    article.id = article_id
                    new_articles.append(article)

        return new_articles


async def collect_region(
    db: Database,
    sources: list[Source],
) -> list[RawArticle]:
    collector = RSSCollector(db)
    all_articles: list[RawArticle] = []

    for source in sources:
        try:
            articles = await collector.fetch(source)
            all_articles.extend(articles)
            logger.info("%s: %d new articles", source.name, len(articles))
        except Exception as e:
            logger.error("%s: ERROR - %s", source.name, e)

    return all_articles


def _parse_date(entry) -> datetime | None:
    """Try to parse publication date from feed entry."""
    for field in ("published", "updated"):
        val = entry.get(field)
        if val:
            try:
                return parsedate_to_datetime(val)
            except Exception:
                pass
        # feedparser also provides parsed versions
        parsed = entry.get(f"{field}_parsed")
        if parsed:
            try:
                return datetime.fromtimestamp(mktime(parsed), tz=timezone.utc)
            except Exception:
                pass
    return None


def _clean_description(entry) -> str | None:
    """Extract plain text description from feed entry."""
    desc = entry.get("summary") or entry.get("description")
    if not desc:
        return None
    # Strip HTML tags (basic)
    text = re.sub(r"<[^>]+>", "", desc).strip()
    return text[:1000] if text else None


def _titles_match(left: str, right: str) -> bool:
    return _normalize_title(left) == _normalize_title(right)


def _normalize_title(title: str) -> str:
    return re.sub(r"\W+", "", title, flags=re.UNICODE).casefold()


def _select_description(
    rss_description: str | None,
    page_description: str | None,
    title_mismatch: bool,
) -> str | None:
    if title_mismatch and page_description:
        return page_description
    return rss_description or page_description
