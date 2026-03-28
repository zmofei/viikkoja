"""Report orchestrator: coordinates highlights, idiom, and template rendering."""

import json
import logging
from datetime import date, datetime, timedelta, timezone

import httpx

from newsbot.article_groups import build_article_groups
from newsbot.config import settings
from newsbot.db import Database
from newsbot.generate.daily_hosts import (
    resolve_report_host_pair,
    select_daily_host_pair,
    serialize_host_pair,
)
from newsbot.generate.highlights import (
    generate_validated_audio_brief,
    generate_validated_highlights,
    generate_validated_highlights_en,
    link_refs,
)
from newsbot.generate.idiom import generate_idiom
from newsbot.generate.selection import (
    SelectionPolicy,
    count_distinct_stories,
    select_display_articles,
    select_highlight_candidates,
)
from newsbot.generate.templates import get_template_env
from newsbot.models import DailyReport, RegionConfig
from newsbot.published_dedup import PublishedDedupStore
from newsbot.regions.base import get_region

logger = logging.getLogger(__name__)


def _selection_policy() -> SelectionPolicy:
    return SelectionPolicy(
        max_display_items=settings.max_report_items,
        max_per_source=settings.max_report_items_per_source,
        max_per_source_family=settings.max_report_items_per_source_family,
        min_items_per_source_family={"YLE": 2},
        max_highlights=settings.highlights_count,
        max_highlight_per_category=3,
    )


_build_article_groups = build_article_groups


async def generate_report(
    db: Database,
    region: RegionConfig,
    report_date: date,
) -> DailyReport | None:
    """Generate a daily report for the given region and date."""
    # Rolling 24-hour window: adapts automatically to any schedule
    since_utc = datetime.now(timezone.utc) - timedelta(hours=24)
    logger.info("Article window: %s → now", since_utc.isoformat())

    highlight_articles = db.get_top_articles(region.slug, since_utc, settings.min_score)
    all_articles = db.get_all_articles(region.slug, since_utc)
    if not highlight_articles:
        logger.info("No articles above score %.1f since %s", settings.min_score, since_utc)
        return None

    with PublishedDedupStore(settings.published_dedup_db_path) as dedup_store:
        # Clear same-day dedup entries so re-runs on the same day start fresh
        purged = dedup_store.purge_same_day(region.slug, report_date)
        if purged:
            logger.info("Cleared %d same-day dedup entries for clean re-run", purged)

        existing = db.get_report(region.slug, report_date)
        if existing:
            logger.info("Re-generating existing report for %s", report_date)
        else:
            highlight_articles, removed_recent = dedup_store.filter_recent(
                region.slug,
                highlight_articles,
                report_date,
                settings.published_dedup_keep_days,
            )
            if removed_recent:
                logger.info(
                    "Filtered %d recently published article(s) (%d-day window)",
                    removed_recent,
                    settings.published_dedup_keep_days,
                )
            if not highlight_articles:
                logger.info("No articles left after recent-publication dedup")
                return None

        policy = _selection_policy()
        selected_articles = select_display_articles(highlight_articles, policy)
        logger.info(
            "%d above threshold, using top %d; %d total articles",
            len(highlight_articles), len(selected_articles), len(all_articles),
        )

        # ── Prepare unique-story highlight input
        highlights_input = select_highlight_candidates(selected_articles, policy)
        highlight_count = min(policy.max_highlights, count_distinct_stories(highlights_input))

        # ── Generate highlights via LLM, then link [N] refs to source URLs
        highlights_md = generate_validated_highlights(
            highlights_input, highlight_count, region.slug,
        )
        highlights_md = link_refs(highlights_md, highlights_input)
        audio_brief_md = generate_validated_audio_brief(
            highlights_input, highlight_count, region.slug,
        )
        audio_brief_md = link_refs(audio_brief_md, highlights_input)

        # ── Finnish idiom: evening reuses morning's, morning generates new
        edition = "evening" if region.slug.endswith("-evening") else "morning"
        if edition == "evening":
            morning_slug = region.slug.removesuffix("-evening")
            morning_report = db.get_report(morning_slug, report_date)
            idiom = _load_report_idiom(morning_report) if morning_report else None
        else:
            recent_idioms = dedup_store.get_recent_idioms(
                region.slug,
                report_date,
                settings.published_idiom_keep_days,
            )
            idiom = generate_idiom(region.slug, report_date, recent_idioms)

        # ── Render templates
        env = get_template_env()
        date_str = report_date.isoformat()
        stem = f"{date_str}-evening" if edition == "evening" else date_str
        hero_image = _fetch_hero_image()
        now = datetime.now(timezone.utc)

        displayed_count = len(all_articles)
        audio_host_pair = select_daily_host_pair(edition)
        article_groups = _build_article_groups(all_articles, region.categories)

        template_vars = dict(
            date=report_date,
            region=region,
            edition=edition,
            highlights=highlights_md,
            all_articles=all_articles,
            article_groups=article_groups,
            article_count=displayed_count,
            audio_hosts_label=audio_host_pair.display_label,
            stem=stem,
            hero_image=hero_image,
            idiom=idiom,
        )

        md_template = env.get_template("report.md.j2")
        report_md = md_template.render(**template_vars)

        html_template = env.get_template("report.html.j2")
        report_html = html_template.render(**template_vars)

        report = DailyReport(
            region=region.slug,
            date=report_date,
            edition=edition,
            highlights_md=highlights_md,
            audio_brief_md=audio_brief_md,
            idiom_json=json.dumps(idiom, ensure_ascii=False) if idiom else None,
            categories_json=json.dumps(
                {
                    "articles": highlights_input,
                    "all_articles": all_articles,
                    "audio_hosts": serialize_host_pair(audio_host_pair),
                },
                ensure_ascii=False,
            ),
            full_report_md=report_md,
            full_report_html=report_html,
            article_count=displayed_count,
            generated_at=now,
        )

        db.upsert_report(report)
        if existing:
            logger.info("Updated existing report for %s", report_date)
        else:
            logger.info("Created new report for %s", report_date)
        dedup_store.record_published(region.slug, report_date, selected_articles)
        dedup_store.purge_old_entries(report_date, settings.published_dedup_keep_days)
        if edition != "evening":
            dedup_store.record_idiom(region.slug, report_date, idiom)
            dedup_store.purge_old_idioms(report_date, settings.published_idiom_keep_days)

        # ── Persist articles + highlights for weekly podcast
        for article in selected_articles:
            dedup_store.record_weekly_article(region.slug, report_date, article)
        dedup_store.record_weekly_highlight(
            region.slug, report_date, highlights_md, displayed_count
        )
        dedup_store.purge_old_weekly_articles(report_date, keep_days=30)
        dedup_store.purge_old_weekly_highlights(report_date, keep_days=30)

        return report


def rerender_report(db: Database, report: DailyReport) -> DailyReport:
    """Re-render report HTML/MD from current templates using existing DB data.

    No LLM or API calls. Reuses the hero image URL from the existing HTML.
    Updates the report in the DB and returns the updated report.
    """
    region = get_region(report.region)
    rerender_report_content(report, region)
    db.upsert_report(report)
    return report


def rerender_report_content(report: DailyReport, region: RegionConfig) -> DailyReport:
    """Re-render report HTML/MD from stored payloads without DB writes."""
    env = get_template_env()
    edition = report.edition
    stem = report.stem
    hero_image = _extract_hero_image(report.full_report_html)
    all_articles = _load_report_articles(report).get("all_articles", [])
    idiom = _load_report_idiom(report)
    article_groups = _build_article_groups(all_articles, region.categories)

    template_vars = dict(
        date=report.date,
        region=region,
        edition=edition,
        highlights=report.highlights_md,
        all_articles=all_articles,
        article_groups=article_groups,
        article_count=report.article_count,
        audio_hosts_label=resolve_report_host_pair(report).display_label,
        stem=stem,
        hero_image=hero_image,
        idiom=idiom,
    )

    report.full_report_md = env.get_template("report.md.j2").render(**template_vars)
    report.full_report_html = env.get_template("report.html.j2").render(**template_vars)
    return report


def generate_english_report(
    region: RegionConfig,
    report_date: date,
    report: DailyReport,
) -> str | None:
    """Generate English-only report HTML from the same data as the Chinese report.

    Returns rendered HTML string, or None if no articles available.
    No audio, no idiom, no audio brief. Reuses article selection from
    the Chinese pipeline via the stored categories_json.
    """
    # Reconstruct articles from stored categories_json
    data = _load_report_articles(report)
    highlights_input: list[dict] = data.get("articles", [])
    all_articles: list[dict] = data.get("all_articles", [])

    if not highlights_input:
        logger.info("No articles for English report on %s", report_date)
        return None

    policy = _selection_policy()
    highlight_count = min(
        policy.max_highlights,
        count_distinct_stories(highlights_input),
    )

    highlights_md = generate_validated_highlights_en(
        highlights_input, highlight_count, region.slug,
    )
    highlights_md = link_refs(highlights_md, highlights_input)

    env = get_template_env()
    hero_image = ""
    # Reuse hero image from Chinese report if available
    import re as _re

    hero_match = _re.search(
        r'class="hero">\s*<img\s+src="([^"]+)"',
        report.full_report_html,
    )
    if hero_match:
        hero_image = hero_match.group(1)

    edition = report.edition
    template_vars = dict(
        date=report_date,
        region=region,
        edition=edition,
        highlights=highlights_md,
        all_articles=all_articles,
        article_groups=_build_article_groups(all_articles, region.categories),
        article_count=len(all_articles),
        stem=report.stem,
        hero_image=hero_image,
    )

    html_template = env.get_template("report_en.html.j2")
    return html_template.render(**template_vars)


def _fetch_hero_image() -> str:
    """Fetch a random Finland photo URL from Unsplash API."""
    try:
        resp = httpx.get(
            "https://api.unsplash.com/photos/random",
            params={"query": "finland nature", "orientation": "landscape"},
            headers={"Authorization": f"Client-ID {settings.unsplash_key}"},
            timeout=10,
        )
        if resp.status_code == 200:
            return resp.json()["urls"]["regular"]
    except Exception as e:
        logger.warning("Unsplash fetch failed: %s", e)
    return ""


def _load_report_articles(report: DailyReport) -> dict:
    if report.categories_json:
        try:
            return json.loads(report.categories_json)
        except json.JSONDecodeError:
            pass
    return {}


def _load_report_idiom(report: DailyReport):
    if report.idiom_json:
        try:
            return json.loads(report.idiom_json)
        except json.JSONDecodeError:
            pass
    return None


def _extract_hero_image(report_html: str) -> str:
    import re

    hero_match = re.search(r'class="hero">\s*<img\s+src="([^"]+)"', report_html)
    return hero_match.group(1) if hero_match else ""
