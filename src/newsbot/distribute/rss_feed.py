import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path

from newsbot.config import settings
from newsbot.db import Database
from newsbot.distribute.report_titles import extract_report_headline, format_report_title_zh
from newsbot.generate.templates import get_xml_template_env
from newsbot.models import DailyReport

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FeedItem:
    report: DailyReport
    title: str


def _build_feed_items(reports: list[DailyReport]) -> list[FeedItem]:
    items: list[FeedItem] = []
    for report in reports:
        headline = extract_report_headline(report.full_report_html)
        items.append(
            FeedItem(
                report=report,
                title=format_report_title_zh(report.date, headline),
            )
        )
    return items


def _feed_regions(region: str) -> list[str]:
    """Return all sibling regions that share a single RSS feed."""
    base = region.removesuffix("-evening")
    candidates = [base, f"{base}-evening"]
    return candidates


def publish_feed(db: Database, region: str, output_dir: Path, base_url: str = ""):
    """Generate RSS 2.0 feed (feed.xml)."""
    regions = _feed_regions(region)
    reports = db.get_recent_reports_multi(regions, limit=30)
    if not reports:
        return

    url = base_url or settings.base_url

    env = get_xml_template_env()
    template = env.get_template("feed.xml.j2")
    now = format_datetime(datetime.now(timezone.utc))
    image = f"{url}/icon.svg" if url else ""

    xml = template.render(
        items=_build_feed_items(reports),
        base_url=url,
        image_url=image,
        updated=now,
        feed_filename="feed.xml",
    )
    feed_path = output_dir / "feed.xml"
    feed_path.write_text(xml, encoding="utf-8")
    logger.info("Published: %s", feed_path)
