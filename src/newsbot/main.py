import asyncio
import logging
from collections import Counter
from datetime import date
from pathlib import Path

import click

from newsbot.config import settings
from newsbot.db import Database
from newsbot.regions.base import get_region

logger = logging.getLogger(__name__)


def _summarize_source_counts(articles) -> str:
    counts = Counter(
        article.source_name for article in articles if getattr(article, "source_name", "")
    )
    if not counts:
        return "—"
    parts = [f"{name} {count}" for name, count in counts.most_common(4)]
    remaining = len(counts) - 4
    if remaining > 0:
        parts.append(f"+{remaining} 个来源")
    return "，".join(parts)


def _validate_report_links(db: Database, report, region):
    """Run source-link validation and persist any corrected report payload."""
    from newsbot.validate.source_links import validate_report_source_links

    result = validate_report_source_links(report, region)
    if result.changed:
        db.upsert_report(report)
        logger.info(
            "Source-link validation updated %d article(s): %d relinked, %d unlinked",
            result.relinked_count + result.unlinked_count,
            result.relinked_count,
            result.unlinked_count,
        )
    elif result.checked_count:
        logger.info(
            "Source-link validation checked %d article(s), no changes",
            result.checked_count,
        )
    return result


def _recent_script_reports(db: Database, region_slug: str, report_date: date):
    """Load prior reports used as optional script continuity context."""
    getter = getattr(db, "get_recent_reports_before", None)
    if getter is None:
        return []
    return getter(
        region_slug,
        before_date=report_date,
        days=settings.daily_script_recent_context_days,
    )


@click.group()
def cli():
    """Daily Finnish news digest for Chinese speakers.

    Pipeline stages (in order): collect -> analyze -> generate -> publish.
    Use 'run' to execute all stages, or run each stage individually.
    Default region: finland. Reports output to data/output/reports/.

    Review tool: use 'benchmark-scripts' to compare daily script outputs
    from one or more LLM providers without running TTS.
    """
    logging.basicConfig(
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        level=logging.INFO,
    )


@cli.command()
@click.option("--region", default=settings.default_region, help="Region slug")
def collect(region: str):
    """Fetch new articles from RSS feeds into the database.

    Deduplicates by GUID -- safe to run multiple times per day.
    No API keys needed. Run this before 'analyze'.
    """
    asyncio.run(_collect(region))


async def _collect(region_slug: str):
    from newsbot.collect.rss import collect_region

    region = get_region(region_slug)
    with Database(settings.db_path) as db:
        logger.info("Collecting articles for %s...", region.name)
        articles = await collect_region(db, region.sources)
        logger.info("Done: %d new articles collected", len(articles))


@cli.command()
@click.option("--region", default=settings.default_region, help="Region slug")
def analyze(region: str):
    """Score and categorize collected articles via LLM.

    Processes articles not yet scored. Each article gets a relevance
    score (0-10), Chinese title/summary, and category.
    Requires: NEWSBOT_OPENAI_API_KEY. Run after 'collect'.
    """
    asyncio.run(_analyze(region))


async def _analyze(region_slug: str):
    from newsbot.analyze.scorer import score_articles

    region = get_region(region_slug)
    with Database(settings.db_path) as db:
        pending = db.get_pending_articles(region_slug)
        if not pending:
            logger.info("No pending articles to analyze")
            return

        logger.info("Analyzing %d articles for %s...", len(pending), region.name)
        analyzed = await score_articles(db, pending, region)

        scores = [a.score for a in analyzed]
        if scores:
            above_threshold = sum(1 for s in scores if s >= settings.min_score)
            logger.info(
                "Done: %d scored, %d above threshold (%.1f)",
                len(analyzed),
                above_threshold,
                settings.min_score,
            )
            avg = sum(scores) / len(scores)
            logger.info("Score range: %.1f - %.1f, avg: %.1f", min(scores), max(scores), avg)


@cli.command()
@click.option("--region", default=settings.default_region, help="Region slug")
@click.option("--date", "report_date", default=None, help="Report date (YYYY-MM-DD)")
@click.option("--skip-audio", is_flag=True, default=False, help="Only write the report")
@click.option(
    "--script-provider",
    default=None,
    help="Daily script LLM provider (openai or anthropic)",
)
@click.option("--script-model", default=None, help="Override daily script model")
def generate(
    region: str,
    report_date: str | None,
    skip_audio: bool,
    script_provider: str | None,
    script_model: str | None,
):
    """Generate report HTML + MP3 audio from analyzed articles.

    Builds highlights (LLM), Finnish idiom (LLM), renders HTML via
    Jinja2, then generates audio via ByteDance TTS + edge-tts + ffmpeg.
    Output: data/output/reports/YYYY-MM-DD.html and .mp3.
    Requires: NEWSBOT_OPENAI_API_KEY, NEWSBOT_VOLCENGINE_APP_ID,
    NEWSBOT_VOLCENGINE_ACCESS_TOKEN. Run after 'analyze'.
    """
    asyncio.run(_generate(region, report_date, skip_audio, script_provider, script_model))


async def _generate(
    region_slug: str,
    report_date_str: str | None = None,
    skip_audio: bool = False,
    script_provider: str | None = None,
    script_model: str | None = None,
):
    from newsbot.generate.audio import generate_audio
    from newsbot.generate.report import generate_report

    region = get_region(region_slug)
    report_date = date.fromisoformat(report_date_str) if report_date_str else date.today()

    with Database(settings.db_path) as db:
        logger.info("Generating report for %s on %s...", region.name, report_date)
        report = await generate_report(db, region, report_date)
        if report:
            _validate_report_links(db, report, region)

        if report and not skip_audio:
            logger.info("Generating audio...")
            recent_reports = _recent_script_reports(db, region_slug, report_date)
            audio = await generate_audio(
                report,
                settings.output_dir,
                artifacts_dir=settings.artifacts_dir,
                recent_reports=recent_reports,
                script_provider=script_provider,
                script_model=script_model,
            )
            report.audio_path = audio.path
            db.update_report_audio(
                region_slug,
                report_date,
                audio.path,
                audio.duration,
                audio.size,
            )
            logger.info("Audio: %s (%s, %d bytes)", audio.path, audio.duration, audio.size)
        elif report:
            logger.info("Report generated without audio (--skip-audio)")

        # ── English report (text-only)
        if report:
            from newsbot.generate.report import generate_english_report

            logger.info("Generating English report...")
            en_html = generate_english_report(region, report_date, report)
            if en_html:
                from newsbot.distribute.static_site import publish_english_report

                publish_english_report(
                    en_html,
                    report_date,
                    settings.output_dir,
                    stem_override=report.stem,
                )
                logger.info("English report generated for %s", report_date)


@cli.command()
@click.option("--region", default=settings.default_region, help="Region slug")
@click.option("--date", "report_date", default=None, help="Report date (YYYY-MM-DD)")
@click.option(
    "--script-provider",
    default=None,
    help="Daily script LLM provider (openai or anthropic)",
)
@click.option("--script-model", default=None, help="Override daily script model")
@click.option(
    "--reuse-script",
    is_flag=True,
    default=False,
    help="Reuse data/output/reports/YYYY-MM-DD.script.json instead of regenerating the script",
)
def audio(
    region: str,
    report_date: str | None,
    script_provider: str | None,
    script_model: str | None,
    reuse_script: bool,
):
    """Generate audio from an existing report using an app-authored daily script."""
    asyncio.run(_audio(region, report_date, script_provider, script_model, reuse_script))


async def _audio(
    region_slug: str,
    report_date_str: str | None = None,
    script_provider: str | None = None,
    script_model: str | None = None,
    reuse_script: bool = False,
):
    from newsbot.generate.audio import generate_audio

    report_date = date.fromisoformat(report_date_str) if report_date_str else date.today()

    with Database(settings.db_path) as db:
        report = db.get_report(region_slug, report_date)
        if not report:
            logger.warning("No report found for %s on %s", region_slug, report_date)
            return

        logger.info("Generating audio for %s on %s...", region_slug, report_date)
        recent_reports = None
        if reuse_script:
            logger.info("Reusing saved daily script artifact for %s", report_date)
        else:
            recent_reports = _recent_script_reports(db, region_slug, report_date)
        audio_result = await generate_audio(
            report,
            settings.output_dir,
            artifacts_dir=settings.artifacts_dir,
            recent_reports=recent_reports,
            script_provider=script_provider,
            script_model=script_model,
            reuse_saved_script=reuse_script,
        )
        db.update_report_audio(
            region_slug,
            report_date,
            audio_result.path,
            audio_result.duration,
            audio_result.size,
        )
        logger.info(
            "Audio: %s (%s, %d bytes)",
            audio_result.path,
            audio_result.duration,
            audio_result.size,
        )


@cli.command("benchmark-scripts")
@click.option(
    "--region",
    default=settings.default_region,
    help="Region slug for the existing report to benchmark",
)
@click.option(
    "--date",
    "report_date",
    default=None,
    help="Report date to load from the DB (YYYY-MM-DD)",
)
@click.option(
    "--providers",
    default="openai,anthropic",
    help="Comma-separated providers to run (for example: anthropic or openai,anthropic)",
)
@click.option(
    "--output-dir",
    default="data/script_benchmarks",
    help="Base directory for saved artifacts; output goes under OUTPUT_DIR/YYYY-MM-DD/",
)
def benchmark_scripts(region: str, report_date: str | None, providers: str, output_dir: str):
    """Generate reviewable daily scripts without running TTS.

    Reads an existing report from the DB, builds the same daily script prompt
    used by audio generation, then runs one or more LLM providers and saves
    artifacts for manual review.

    Saved per provider: `.script.txt` readable transcript, `.script.json` raw
    dialogue JSON, `.script.prompt.txt` exact system + user prompt, and
    `.script.meta.json` model, timing, token, and size metadata.

    Typical workflow:
    1. Run `newsbot generate --skip-audio --date YYYY-MM-DD`
    2. Run `newsbot benchmark-scripts --date YYYY-MM-DD --providers anthropic`

    Use a different --output-dir if you want to keep multiple runs from the
    same provider instead of overwriting the previous artifacts.
    """
    asyncio.run(_benchmark_scripts(region, report_date, providers, output_dir))


async def _benchmark_scripts(
    region_slug: str,
    report_date_str: str | None = None,
    providers_csv: str = "openai,anthropic",
    output_dir_str: str = "data/script_benchmarks",
):
    from newsbot.generate.daily_script import benchmark_daily_dialogue, normalize_provider

    report_date = date.fromisoformat(report_date_str) if report_date_str else date.today()
    providers = [normalize_provider(p) for p in providers_csv.split(",") if p.strip()]

    with Database(settings.db_path) as db:
        report = db.get_report(region_slug, report_date)
        if not report:
            logger.warning(
                "No report found for %s on %s. Run `newsbot generate --skip-audio` first.",
                region_slug,
                report_date,
            )
            return

        benchmark_dir = Path(output_dir_str) / report_date.isoformat()
        recent_reports = _recent_script_reports(db, region_slug, report_date)
        results = benchmark_daily_dialogue(
            report,
            recent_reports=recent_reports,
            providers=providers,
            output_dir=benchmark_dir,
        )
        for result in results:
            logger.info(
                "Saved %s/%s benchmark: %d turns, %d chars",
                result.provider,
                result.model,
                len(result.dialogue),
                sum(len(turn["text"]) for turn in result.dialogue),
            )
        logger.info("Benchmark artifacts: %s", benchmark_dir)


@cli.command()
@click.option("--region", default=settings.default_region, help="Region slug")
@click.option("--date", "report_date", default=None, help="Report date (YYYY-MM-DD)")
@click.option("--email", "send_email", is_flag=True, default=False, help="Send email")
@click.option("--to", "email_to", default=None, help="Send to this address only (for testing)")
@click.option(
    "--rerender",
    is_flag=True,
    default=False,
    help="Re-render report from template using DB data, no LLM calls",
)
@click.option("--wechat", "send_wechat", is_flag=True, default=False, help="Publish to WeChat")
def publish(
    region: str,
    report_date: str | None,
    send_email: bool,
    email_to: str | None,
    rerender: bool,
    send_wechat: bool,
):
    """Write report to static site, rebuild index + RSS feed.

    Reads a generated report from the DB and writes it to
    data/output/ (report HTML, index.html, feed.xml, sitemap,
    robots.txt, llms.txt). No LLM calls.

    Use --rerender to re-render report HTML from the current template
    using existing DB data (highlights, articles, idiom). Useful after
    template changes without re-running the full pipeline.

    Use --email to send the newsletter via Resend to all subscribers.
    Use --to EMAIL to send to a single address for testing (implies --email,
    bypasses subscriber list and email_enabled check).

    Requires: NEWSBOT_RESEND_API_KEY (if --email or --to).
    Run after 'generate'.
    """
    from newsbot.distribute.rss_feed import publish_feed
    from newsbot.distribute.static_site import publish_index, publish_report

    with Database(settings.db_path) as db:
        rd = date.fromisoformat(report_date) if report_date else date.today()
        region_config = get_region(region)

        report = db.get_report(region, rd)
        if not report:
            logger.warning("No report found for %s on %s", region, rd)
            return

        if rerender:
            from newsbot.generate.report import rerender_report

            report = rerender_report(db, report)
            logger.info("Re-rendered report HTML from template for %s", rd)

        _validate_report_links(db, report, region_config)

        output_dir = settings.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)

        logger.info("Publishing report for %s...", rd)
        publish_report(report, output_dir)
        publish_index(output_dir)
        publish_feed(db, region, output_dir)

        # English site
        from newsbot.distribute.static_site import publish_english_index

        en_report_path = output_dir / "en" / "reports" / f"{rd.isoformat()}.html"
        if en_report_path.exists():
            publish_english_index(output_dir)
            logger.info("Published English index")

        if email_to or send_email:
            from newsbot.distribute.email import send_newsletter

            sent = send_newsletter(report, to_override=email_to)
            if sent:
                logger.info("Email sent to %d recipient(s)", sent)

        if send_wechat:
            from newsbot.distribute.wechat import publish_wechat

            if publish_wechat(report):
                logger.info("Published to WeChat Official Account")


@cli.command("group-message")
@click.option("--region", default=settings.default_region, help="Region slug")
@click.option(
    "--date", "report_date", default=None, help="Report date (YYYY-MM-DD), defaults to latest"
)
def group_message(region: str, report_date: str | None):
    """Generate and email a WeChat group message from an existing report.

    Reads the report from the DB, generates a short conversational message
    via LLM, saves it to .group-msg.txt, and emails it to NEWSBOT_GROUP_MSG_EMAIL.

    If --date is omitted, uses the latest report for the region.
    """
    from newsbot.distribute.group_message import (
        generate_group_message,
        save_group_message,
        send_group_message_email,
    )

    with Database(settings.db_path) as db:
        if report_date:
            rd = date.fromisoformat(report_date)
            report = db.get_report(region, rd)
        else:
            reports = db.get_recent_reports(region, limit=1)
            report = reports[0] if reports else None

        if not report:
            logger.warning(
                "No report found for %s%s", region, f" on {report_date}" if report_date else ""
            )
            return

        logger.info("Generating group message for %s on %s...", region, report.date)
        msg = generate_group_message(report)
        if not msg:
            logger.warning("Failed to generate group message")
            return

        output_dir = settings.output_dir
        msg_path = save_group_message(msg, output_dir, report.stem)
        logger.info("Saved: %s", msg_path)
        click.echo(f"\n{msg}\n")

        if settings.group_msg_email:
            sent = send_group_message_email(msg, settings.group_msg_email)
            if sent:
                logger.info("Emailed to %s", settings.group_msg_email)
            else:
                logger.warning("Failed to send email")
        else:
            logger.info("NEWSBOT_GROUP_MSG_EMAIL not set, skipping email")


@cli.command()
@click.option("--region", default=settings.default_region, help="Region slug")
def site(region: str):
    """Rebuild index.html + feed.xml from existing reports in DB.

    No LLM or TTS calls -- just re-renders the index page and RSS
    feed from whatever reports already exist. Use this after manual
    fixes or to refresh the index without re-running the pipeline.
    """
    from newsbot.distribute.rss_feed import publish_feed
    from newsbot.distribute.static_site import publish_index

    with Database(settings.db_path) as db:
        output_dir = settings.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)

        publish_index(output_dir)
        publish_feed(db, region, output_dir)

        # English index
        from newsbot.distribute.static_site import publish_english_index

        en_reports_dir = output_dir / "en" / "reports"
        if en_reports_dir.exists() and any(en_reports_dir.glob("*.html")):
            publish_english_index(output_dir)

        logger.info("Rebuilt: %s/index.html + feed.xml", output_dir)


@cli.command("validate-links")
@click.option("--region", default=settings.default_region, help="Region slug")
@click.option("--date", "report_date", default=None, help="Report date (YYYY-MM-DD)")
def validate_links(region: str, report_date: str | None):
    """Re-validate source links in a published report.

    Fetches each article URL, checks if the live page still matches the
    stored title. Relinks or unlinks drifted URLs, re-renders the report
    HTML, and republishes the static site. No LLM calls.

    Useful as a scheduled post-deploy check to catch URL drift that
    happens after the main pipeline runs.
    """
    from newsbot.distribute.rss_feed import publish_feed
    from newsbot.distribute.static_site import publish_index, publish_report

    rd = date.fromisoformat(report_date) if report_date else date.today()
    region_config = get_region(region)

    with Database(settings.db_path) as db:
        report = db.get_report(region, rd)
        if not report:
            logger.warning("No report found for %s on %s", region, rd)
            return

        result = _validate_report_links(db, report, region_config)
        if not result.changed:
            logger.info("No link changes for %s", rd)
            return

        output_dir = settings.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)

        publish_report(report, output_dir)
        publish_index(output_dir)
        publish_feed(db, region, output_dir)
        fixed = result.relinked_count + result.unlinked_count
        logger.info("Republished site after fixing %d link(s)", fixed)


@cli.command("rebuild-report")
@click.option("--region", default=settings.default_region, help="Region slug")
@click.option("--date", "report_date", default=None, help="Report date (YYYY-MM-DD)")
def rebuild_report_cmd(region: str, report_date: str | None):
    """Re-render and republish a single report from DB data.

    Re-renders the report HTML from the current template using existing
    highlights, articles, and idiom. Then republishes the static site.
    No LLM calls. Useful after template changes or manual DB fixes.
    """
    from newsbot.distribute.rss_feed import publish_feed
    from newsbot.distribute.static_site import publish_index, publish_report
    from newsbot.generate.report import rerender_report

    rd = date.fromisoformat(report_date) if report_date else date.today()

    with Database(settings.db_path) as db:
        report = db.get_report(region, rd)
        if not report:
            logger.warning("No report found for %s on %s", region, rd)
            return

        report = rerender_report(db, report)
        logger.info("Re-rendered report for %s", rd)

        output_dir = settings.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)

        publish_report(report, output_dir)
        publish_index(output_dir)
        publish_feed(db, region, output_dir)
        logger.info("Republished site with rebuilt report for %s", rd)


@cli.command()
@click.option("--region", default=settings.default_region, help="Region slug")
@click.option("--date", "report_date", default=None, help="Report date (YYYY-MM-DD)")
@click.option("--email", "send_email", is_flag=True, default=False, help="Send email")
@click.option("--wechat", "send_wechat", is_flag=True, default=False, help="Publish to WeChat")
@click.option(
    "--script-provider",
    default=None,
    help="Daily script LLM provider (openai or anthropic)",
)
@click.option("--script-model", default=None, help="Override daily script model")
def run(
    region: str,
    report_date: str | None,
    send_email: bool,
    send_wechat: bool,
    script_provider: str | None,
    script_model: str | None,
):
    """Run full daily pipeline end-to-end.

    Executes all stages in order:
      1. collect  -- fetch RSS articles
      2. analyze  -- LLM scoring + categorization
      3. generate -- LLM highlights + idiom, render HTML
      4. audio    -- ByteDance TTS + edge-tts + ffmpeg stitch
      5. publish  -- write static site, index, RSS feed
      6. email    -- send newsletter (only with --email)
      7. wechat   -- publish to WeChat (only with --wechat)
      8. group    -- generate WeChat group message + email draft (if NEWSBOT_GROUP_MSG_EMAIL set)
      9. cleanup  -- purge reports/articles older than NEWSBOT_REPORT_KEEP_DAYS (default 7)

    This is the standard daily invocation. Defaults to today's date.
    Requires: NEWSBOT_OPENAI_API_KEY, NEWSBOT_VOLCENGINE_APP_ID,
    NEWSBOT_VOLCENGINE_ACCESS_TOKEN.
    """
    asyncio.run(_run(region, report_date, send_email, send_wechat, script_provider, script_model))


async def _run(
    region_slug: str,
    report_date_str: str | None = None,
    send_email: bool = False,
    send_wechat: bool = False,
    script_provider: str | None = None,
    script_model: str | None = None,
):
    from newsbot.analyze.scorer import score_articles
    from newsbot.collect.rss import collect_region
    from newsbot.distribute.rss_feed import publish_feed
    from newsbot.distribute.static_site import publish_index, publish_report
    from newsbot.generate.audio import generate_audio
    from newsbot.generate.daily_hosts import resolve_report_host_pair
    from newsbot.generate.report import generate_report
    from newsbot.run_trace import (
        DailyRunTrace,
        build_public_artifacts,
        load_script_trace_observations,
    )

    region = get_region(region_slug)
    report_date = date.fromisoformat(report_date_str) if report_date_str else date.today()
    output_dir = settings.output_dir
    artifacts_dir = settings.artifacts_dir
    trace = DailyRunTrace.for_daily_run(region_slug, report_date)
    report = None
    en_html = None
    current_stage = ""

    def write_trace() -> None:
        reports_dir = output_dir / "reports"
        trace.add_artifacts(
            build_public_artifacts(
                trace,
                report_exists=(reports_dir / trace.report_href).exists(),
                audio_exists=(reports_dir / trace.audio_href).exists(),
            )
        )
        trace.write(output_dir)

    with Database(settings.db_path) as db:
        try:
            # ── Step 1: Collect
            current_stage = "collect"
            trace.start_stage(current_stage)
            logger.info("=" * 50)
            logger.info("Step 1: Collecting articles for %s...", region.name)
            articles = await collect_region(db, region.sources)
            logger.info("Total new: %d", len(articles))
            trace.finish_stage(
                current_stage,
                summary="RSS 抓取完成，新文章已写入数据库。",
                observations={
                    "来源数": len(region.sources),
                    "新增文章": len(articles),
                    "来源分布": _summarize_source_counts(articles),
                },
            )
            write_trace()

            # ── Step 2: Analyze
            current_stage = "analyze"
            trace.start_stage(current_stage)
            pending = db.get_pending_articles(region_slug)
            analyzed = []
            if pending:
                logger.info("Step 2: Analyzing %d articles...", len(pending))
                analyzed = await score_articles(db, pending, region)
            else:
                logger.info("Step 2: No pending articles to analyze")
            scores = [item.score for item in analyzed]
            analyze_observations: dict[str, object] = {
                "待分析": len(pending),
                "已评分": len(analyzed),
                "阈值": settings.min_score,
            }
            if scores:
                analyze_observations["达标"] = sum(
                    1 for score in scores if score >= settings.min_score
                )
                analyze_observations["平均分"] = round(sum(scores) / len(scores), 2)
            trace.finish_stage(
                current_stage,
                summary=(
                    "待分析文章已完成评分。" if pending else "没有待分析文章，本阶段直接跳过。"
                ),
                observations=analyze_observations,
            )
            write_trace()

            # ── Step 3: Generate report
            current_stage = "generate"
            trace.start_stage(current_stage)
            logger.info("Step 3: Generating report for %s...", report_date)
            report = await generate_report(db, region, report_date)
            if not report:
                logger.warning("No report generated (no articles above threshold)")
                trace.finish_stage(
                    current_stage,
                    status="no_report",
                    summary="没有达到阈值的日报，后续阶段已跳过。",
                    observations={
                        "日报日期": report_date.isoformat(),
                        "最低分阈值": settings.min_score,
                    },
                )
                trace.skip_remaining(current_stage, reason="没有生成日报。")
                trace.finalize(status="no_report", summary="当天没有可发布日报。")
                write_trace()
                return
            link_result = _validate_report_links(db, report, region)
            trace.finish_stage(
                current_stage,
                summary="日报正文已生成，并完成原文链接校验。",
                observations={
                    "正文条数": report.article_count,
                    "主持组合": resolve_report_host_pair(report).display_label,
                    "链接检查": link_result.checked_count,
                    "重新链接": link_result.relinked_count,
                    "移除失效链接": link_result.unlinked_count,
                },
            )
            write_trace()

            # ── Step 4: Audio
            current_stage = "audio"
            trace.start_stage(current_stage)
            logger.info("Step 4: Generating audio...")
            recent_reports = _recent_script_reports(db, region_slug, report_date)
            audio = await generate_audio(
                report,
                output_dir,
                artifacts_dir=artifacts_dir,
                recent_reports=recent_reports,
                script_provider=script_provider,
                script_model=script_model,
            )
            report.audio_path = audio.path
            db.update_report_audio(region_slug, report_date, audio.path, audio.duration, audio.size)

            # ── Step 4b: English report (text-only)
            from newsbot.generate.report import generate_english_report

            logger.info("Step 4b: Generating English report...")
            en_html = generate_english_report(region, report_date, report)
            script_observations, script_artifacts = load_script_trace_observations(
                artifacts_dir,
                report_date,
                stem_override=report.stem,
            )
            audio_artifacts: list[tuple[str, str, str]] = []
            audio_path = output_dir / "reports" / f"{report.stem}.mp3"
            if audio_path.exists():
                audio_artifacts.append(("音频文件", audio_path.name, "公开日报音频"))
            audio_artifacts.extend(script_artifacts)
            trace.finish_stage(
                current_stage,
                summary="音频与脚本侧边文件已生成。",
                observations={
                    "音频时长": audio.duration,
                    "音频大小": f"{audio.size} B",
                    "英文页": "已生成" if en_html else "未生成",
                    **script_observations,
                },
                artifacts=audio_artifacts,
            )
            write_trace()

            # ── Step 5: Publish
            current_stage = "publish"
            trace.start_stage(current_stage)
            output_dir.mkdir(parents=True, exist_ok=True)

            logger.info("Step 5: Publishing...")
            publish_report(report, output_dir)
            publish_artifacts = [
                ("日报页面", f"{report_date.isoformat()}.html", "中文日报页面"),
                ("首页", "../index.html", "站点首页"),
                ("RSS", "../feed.xml", "公开订阅源"),
            ]
            if en_html:
                from newsbot.distribute.static_site import (
                    publish_english_index,
                    publish_english_report,
                )

                publish_english_report(en_html, report_date, output_dir, stem_override=report.stem)
                publish_english_index(output_dir)
                publish_artifacts.append(
                    ("英文页", f"../en/reports/{report.stem}.html", "英文文本版")
                )
            publish_index(output_dir)
            publish_feed(db, region_slug, output_dir)
            trace.finish_stage(
                current_stage,
                summary="日报页面、首页和 RSS 已写入输出目录。",
                observations={
                    "中文页": "已发布",
                    "英文页": "已发布" if en_html else "未生成",
                },
                artifacts=publish_artifacts,
            )
            write_trace()

            # ── Step 6: Email
            current_stage = "email"
            trace.start_stage(current_stage)
            if send_email:
                from newsbot.distribute.email import send_newsletter

                sent = send_newsletter(report)
                if sent:
                    logger.info("Step 6: Email sent to %d subscriber(s)", sent)
                trace.finish_stage(
                    current_stage,
                    status="succeeded" if sent else "skipped",
                    summary=(
                        f"邮件发送完成，共 {sent} 封。"
                        if sent
                        else "邮件发送已执行，但没有产生投递。"
                    ),
                    observations={"发送数量": sent},
                )
            else:
                logger.info("Step 6: Skipping email (use --email to send)")
                trace.finish_stage(
                    current_stage,
                    status="skipped",
                    summary="未启用邮件发送。",
                )
            write_trace()

            # ── Step 7: WeChat
            current_stage = "wechat"
            trace.start_stage(current_stage)
            if send_wechat:
                from newsbot.distribute.wechat import publish_wechat

                wechat_published = publish_wechat(report)
                if wechat_published:
                    logger.info("Step 7: Published to WeChat")
                trace.finish_stage(
                    current_stage,
                    status="succeeded" if wechat_published else "skipped",
                    summary=(
                        "微信发布已提交。" if wechat_published else "微信发布已执行，但未完成发布。"
                    ),
                    observations={"发布结果": "已发布" if wechat_published else "未发布"},
                )
            else:
                logger.info("Step 7: Skipping WeChat (use --wechat to publish)")
                trace.finish_stage(
                    current_stage,
                    status="skipped",
                    summary="未启用微信发布。",
                )
            write_trace()

            # ── Step 8: Group message (WeChat group chat draft)
            current_stage = "group_message"
            trace.start_stage(current_stage)
            if settings.group_msg_email:
                from newsbot.distribute.group_message import (
                    generate_group_message,
                    save_group_message,
                    send_group_message_email,
                )

                logger.info("Step 8: Generating WeChat group message...")
                group_msg = generate_group_message(report)
                if group_msg:
                    msg_path = save_group_message(group_msg, artifacts_dir, report.stem)
                    sent_ok = send_group_message_email(group_msg, settings.group_msg_email)
                    logger.info(
                        "Group message: %s (email %s)",
                        msg_path.name,
                        "sent" if sent_ok else "failed",
                    )
                    trace.finish_stage(
                        current_stage,
                        summary="群消息已生成并发送到邮箱。"
                        if sent_ok
                        else "群消息已生成，邮件发送失败。",
                        observations={
                            "文件": msg_path.name,
                            "邮件": "已发送" if sent_ok else "发送失败",
                        },
                    )
                else:
                    trace.finish_stage(
                        current_stage,
                        status="skipped",
                        summary="群消息生成失败（无可用内容）。",
                    )
            else:
                logger.info("Step 8: Skipping group message (NEWSBOT_GROUP_MSG_EMAIL not set)")
                trace.finish_stage(
                    current_stage,
                    status="skipped",
                    summary="未配置群消息邮箱。",
                )
            write_trace()

            # ── Step 9: Cleanup old data (DB + static files)
            current_stage = "cleanup"
            trace.start_stage(current_stage)
            removed = db.purge_old_data(keep_days=settings.report_keep_days)
            if removed:
                logger.info("Step 8: Purged %d old report(s) from DB", removed)
            from newsbot.distribute.static_site import purge_old_report_files

            removed_files = purge_old_report_files(
                output_dir,
                keep_days=settings.report_keep_days,
                artifacts_dir=artifacts_dir,
            )
            trace.finish_stage(
                current_stage,
                summary="数据库和静态文件清理完成。",
                observations={
                    "清理数据库记录": removed,
                    "清理静态文件": removed_files,
                },
            )
            trace.finalize(status="succeeded", summary="日报、音频与运行记录已生成。")
            write_trace()

            stem = report.stem
            logger.info("Done! Report: %s/reports/%s.html", output_dir, stem)
        except Exception as exc:
            if current_stage:
                trace.fail_run(current_stage, exc)
                write_trace()
            raise


# ── Script utilities


@cli.command("script-txt")
@click.argument("json_path", type=click.Path(exists=True))
def script_txt(json_path: str):
    """Regenerate podcast_script.txt from a podcast_script.json.

    Auto-detects speaker key (host/speaker) from the JSON. Works with
    daily, essay, and research scripts.

    Example: newsbot script-txt data/output/essays/my-topic/podcast_script.json
    """
    import json

    src = Path(json_path)
    dialogue = json.loads(src.read_text(encoding="utf-8"))

    if not dialogue:
        raise click.ClickException("Empty script")

    # Auto-detect speaker key
    first = dialogue[0]
    if "host" in first:
        key = "host"
    elif "speaker" in first:
        key = "speaker"
    else:
        raise click.ClickException(
            f"Cannot detect speaker key. First turn keys: {list(first.keys())}"
        )

    txt = "\n\n".join(f"[{turn[key]}] {turn['text']}" for turn in dialogue)
    out = src.with_name("podcast_script.txt")
    out.write_text(txt + "\n", encoding="utf-8")
    click.echo(f"{out} ({len(dialogue)} turns)")


# ── Deploy command


@cli.command("deploy")
@click.option(
    "--source",
    default="data/output/research",
    help="Local directory to deploy (default: data/output/research).",
)
@click.option(
    "--dest",
    default="research",
    help="Destination path inside gh-pages (default: research).",
)
@click.option(
    "--trigger-rebuild/--no-trigger-rebuild",
    default=True,
    help="Trigger the rebuild-site workflow after push (default: yes).",
)
@click.option(
    "--message",
    "-m",
    default=None,
    help="Custom commit message (default: auto-generated from changed files).",
)
def deploy(source: str, dest: str, trigger_rebuild: bool, message: str | None):
    """Push research/essay content to the live site.

    Copies local build artifacts (HTML, MP3, metadata) into the gh-pages
    branch and optionally triggers the rebuild-site workflow so the CDN
    picks up the changes.

    Typical workflow:

    \b
      1. newsbot essay publish --dir data/output/essays/my-topic
      2. newsbot deploy                        # push to gh-pages + rebuild
      3. newsbot deploy --no-trigger-rebuild    # push only, skip workflow

    The command shallow-clones gh-pages into a temp directory, merges your
    local artifacts, commits, and pushes.  It never touches your working
    branch.
    """
    import shutil
    import subprocess
    import tempfile

    source_path = Path(source)
    if not source_path.exists():
        raise click.ClickException(f"Source directory not found: {source}")

    # Get repo remote URL
    result = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise click.ClickException("Could not determine git remote URL")
    remote_url = result.stdout.strip()

    with tempfile.TemporaryDirectory() as tmpdir:
        clone_dir = Path(tmpdir) / "gh-pages"

        # Shallow-clone gh-pages branch
        click.echo("Cloning gh-pages branch…")
        subprocess.run(
            ["git", "clone", "--depth=1", "--branch=gh-pages", remote_url, str(clone_dir)],
            capture_output=True,
            text=True,
            check=True,
        )

        # Copy artifacts into the clone
        dest_path = clone_dir / dest
        dest_path.mkdir(parents=True, exist_ok=True)

        # Copy each item from source into dest
        for item in source_path.iterdir():
            target = dest_path / item.name
            if item.is_dir():
                if target.exists():
                    shutil.rmtree(target)
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)

        click.echo(f"Copied {source} → {dest}/")

        # Check for changes
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True,
            text=True,
            cwd=clone_dir,
        )
        if not status.stdout.strip():
            click.echo("No changes to deploy.")
            return

        # Stage, commit, push
        subprocess.run(["git", "add", "."], cwd=clone_dir, check=True)

        if message is None:
            changed = [line.split()[-1] for line in status.stdout.strip().splitlines()]
            message = f"deploy: update {dest}/ ({len(changed)} files)"

        subprocess.run(
            ["git", "commit", "-m", message],
            capture_output=True,
            text=True,
            cwd=clone_dir,
            check=True,
        )

        click.echo("Pushing to gh-pages…")
        push_result = subprocess.run(
            ["git", "push"],
            capture_output=True,
            text=True,
            cwd=clone_dir,
        )
        if push_result.returncode != 0:
            raise click.ClickException(f"Push failed: {push_result.stderr.strip()}")
        click.echo("Pushed to gh-pages.")

    # Trigger rebuild workflow
    if trigger_rebuild:
        click.echo("Triggering rebuild-site workflow…")
        trigger_result = subprocess.run(
            ["gh", "workflow", "run", "rebuild-site.yml"],
            capture_output=True,
            text=True,
        )
        if trigger_result.returncode != 0:
            click.echo(f"Warning: could not trigger rebuild: {trigger_result.stderr.strip()}")
        else:
            click.echo("Rebuild triggered. Site will update in ~1 min.")


# ── Research episode commands


@cli.group()
def research():
    """Deep-dive research episodes: topic research + interviews → article + podcast."""
    pass


@research.command("init")
@click.option("--topic", required=True, help="Episode topic")
@click.option("--audience", default="芬兰华人", help="Target audience")
@click.option(
    "--tone",
    default="informative",
    type=click.Choice(["informative", "conversational", "investigative"]),
)
@click.option("--region", default=settings.default_region, help="Region slug")
@click.option("--url", "seed_urls", multiple=True, help="Seed URL (repeatable)")
@click.option("--slug", default="", help="Short alphabetic URL slug (e.g. 'asumistuki')")
def research_init(
    topic: str,
    audience: str,
    tone: str,
    region: str,
    seed_urls: tuple[str],
    slug: str,
):
    """Create a new research episode with a brief."""
    from newsbot.research.episode import create_episode

    episode = create_episode(
        topic=topic,
        audience=audience,
        tone=tone,
        seed_urls=list(seed_urls),
        region=region,
        url_slug=slug,
    )
    click.echo(f"Created episode: {episode.id}")
    click.echo(f"  Topic: {topic}")
    click.echo(f"  Brief: data/episodes/{episode.id}/brief.json")
    click.echo('\nEdit brief.json and set "approved": true, then run:')
    click.echo(f"  newsbot research collect --episode {episode.id}")


@research.command("list")
@click.option("--region", default=None, help="Filter by region")
@click.option("--status", default=None, help="Filter by status")
def research_list(region: str | None, status: str | None):
    """List research episodes."""
    from newsbot.research.episode import list_episodes

    episodes = list_episodes(region=region, status=status)
    if not episodes:
        click.echo("No episodes found.")
        return

    for ep in episodes:
        click.echo(f"  {ep['id']}  [{ep['status']}]  {ep['topic']}")


@research.command("status")
@click.option("--episode", required=True, help="Episode ID (slug)")
def research_status(episode: str):
    """Show detailed status of a research episode."""
    from newsbot.research.episode import load_episode

    ep = load_episode(episode)
    click.echo(f"Episode: {ep.id}")
    click.echo(f"  Region:     {ep.region}")
    click.echo(f"  Status:     {ep.status}")
    click.echo(f"  Topic:      {ep.brief.topic if ep.brief else '—'}")
    if ep.brief and ep.brief.public_title:
        click.echo(f"  Public:     {ep.brief.public_title}")
    click.echo(f"  Approved:   {ep.brief.approved if ep.brief else False}")
    click.echo(f"  Sources:    {len(ep.sources)}")
    click.echo(f"  Interviews: {len(ep.interviews)}")
    click.echo(f"  Evidence:   {'frozen' if ep.evidence and ep.evidence.frozen else 'not ready'}")
    click.echo(f"  Drafts:     {len(ep.drafts)}")
    click.echo(f"  Critiques:  {len(ep.critiques)}")
    click.echo(f"  Created:    {ep.created_at.strftime('%Y-%m-%d %H:%M')}")
    click.echo(f"  Updated:    {ep.updated_at.strftime('%Y-%m-%d %H:%M')}")


@research.command("approve")
@click.option("--episode", required=True, help="Episode ID (slug)")
def research_approve(episode: str):
    """Approve the final script for rendering."""
    from newsbot.research.episode import advance_status, load_episode, require_status

    ep = load_episode(episode)
    require_status(ep, {"revised", "critiqued", "drafted"})

    if not ep.drafts:
        raise click.ClickException("No drafts found. Run 'write' first.")

    # Copy latest draft as final script
    latest = max(ep.drafts, key=lambda d: d.version)
    ep.final_script_md = latest.content_md
    advance_status(ep, "approved")
    click.echo(f"Episode {episode} approved. Run 'render' to generate outputs.")


@research.command("collect")
@click.option("--episode", required=True, help="Episode ID (slug)")
@click.option("--force", is_flag=True, help="Re-scrape all URLs from scratch")
def research_collect(episode: str, force: bool):
    """Scrape seed URLs, follow links, and extract content."""
    from newsbot.research.pipeline import run_collect

    asyncio.run(run_collect(episode, force=force))


@research.command("interview")
@click.option("--episode", required=True, help="Episode ID (slug)")
@click.option("--audio", default=None, help="Path to audio file")
@click.option("--text", default=None, help="Path to text file")
@click.option("--interactive", is_flag=True, help="Guided Q&A mode")
@click.option("--speaker", default="interviewee", help="Speaker name")
def research_interview(
    episode: str,
    audio: str | None,
    text: str | None,
    interactive: bool,
    speaker: str,
):
    """Ingest interview material (audio, text, or guided Q&A)."""
    from newsbot.research.pipeline import (
        run_interview_audio,
        run_interview_interactive,
        run_interview_text,
    )

    if audio:
        run_interview_audio(episode, audio, speaker)
    elif text:
        run_interview_text(episode, text, speaker)
    elif interactive:
        run_interview_interactive(episode, speaker)
    else:
        raise click.ClickException("Specify --audio, --text, or --interactive")


@research.command("verify")
@click.option("--episode", required=True, help="Episode ID (slug)")
@click.option("--force", is_flag=True, help="Re-call LLM even if cached")
def research_verify(episode: str, force: bool):
    """Extract claims, label confidence, freeze evidence pack."""
    from newsbot.research.pipeline import run_verify

    run_verify(episode, force=force)


@research.command("write")
@click.option("--episode", required=True, help="Episode ID (slug)")
def research_write(episode: str):
    """Generate outline + draft from frozen evidence."""
    from newsbot.research.pipeline import run_write

    run_write(episode)


@research.command("critique")
@click.option("--episode", required=True, help="Episode ID (slug)")
def research_critique(episode: str):
    """Score the latest draft against the rubric."""
    from newsbot.research.pipeline import run_critique

    run_critique(episode)


@research.command("revise")
@click.option("--episode", required=True, help="Episode ID (slug)")
def research_revise(episode: str):
    """Revise draft based on critique feedback."""
    from newsbot.research.pipeline import run_revise

    run_revise(episode)


@research.command("render")
@click.option("--episode", required=True, help="Episode ID (slug)")
@click.option(
    "--intro-note",
    default="",
    help="Special intro instructions for podcast (e.g. first episode intro)",
)
def research_render(episode: str, intro_note: str):
    """Generate article HTML + podcast script from approved episode."""
    from newsbot.research.pipeline import run_render

    run_render(episode, intro_note=intro_note)


@research.command("tts")
@click.option("--episode", required=True, help="Episode ID (slug)")
def research_tts(episode: str):
    """Generate podcast MP3 from podcast_script.json via ByteDance TTS.

    Stitches the final MP3 with research intro/outro music (3s crossfade).
    """
    from newsbot.research.pipeline import run_tts

    asyncio.run(run_tts(episode))


@research.command("publish")
@click.option("--episode", required=True, help="Episode ID (slug)")
@click.option(
    "--audio-url",
    default=None,
    help="External audio URL (e.g. Pinecast). Skips local MP3 copy.",
)
def research_publish(episode: str, audio_url: str | None):
    """Publish a rendered research episode to the static site.

    Writes HTML + metadata to data/output/research/. Run 'newsbot deploy'
    afterwards to push to the live site.
    """
    from newsbot.distribute.static_site import publish_index, publish_research_episode

    output_dir = settings.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    entry = publish_research_episode(episode, output_dir, audio_url=audio_url)
    publish_index(output_dir)

    click.echo(f"Published research episode: {entry.title}")
    click.echo(f"  Article: data/output/{entry.article_path}")
    if entry.audio_path:
        click.echo(f"  Audio:   data/output/{entry.audio_path}")


@research.command("run")
@click.option("--episode", required=True, help="Episode ID (slug)")
def research_run(episode: str):
    """Run full pipeline: collect → verify → write → critique → revise."""
    from newsbot.research.pipeline import run_full_pipeline

    asyncio.run(run_full_pipeline(episode))


# ── Essay (standalone podcast) commands


@cli.group()
def essay():
    """Standalone essay podcast episodes: source material → script → TTS."""
    pass


@essay.command("script")
@click.option("--topic", required=True, help="Episode topic/title")
@click.option("--sources", "source_paths", multiple=True, help="Source text file (repeatable)")
@click.option("--brief", required=True, help="User's angle/thesis (text or file path)")
@click.option(
    "--output-dir",
    default="data/output/essays/",
    help="Output directory for script artifacts",
)
@click.option("--model", default="claude-opus-4-6", help="LLM model override")
def essay_script(
    topic: str,
    source_paths: tuple[str],
    brief: str,
    output_dir: str,
    model: str,
):
    """Generate a dual-host podcast script from source material + user brief."""
    from newsbot.essay.script import (
        generate_essay_script,
        load_brief,
        load_sources,
        save_essay_artifacts,
    )
    from newsbot.research.podcast_script import fix_short_turns, lint_audio_number_issues

    sources_text = ""
    if source_paths:
        sources_text = load_sources([Path(p) for p in source_paths])
    brief_text = load_brief(brief)

    dialogue, system_prompt, user_prompt, elapsed = generate_essay_script(
        topic=topic,
        sources_text=sources_text,
        brief=brief_text,
        model=model,
    )

    dialogue, short_fixes = fix_short_turns(dialogue, speaker_key="host")
    warnings = lint_audio_number_issues(dialogue)

    if short_fixes or warnings:
        click.echo("\n── Audio review ──")
        for fix in short_fixes:
            click.echo(click.style(f"  FIXED: {fix}", fg="green"))
        for warning in warnings:
            click.echo(click.style(f"  WARN:  {warning}", fg="yellow"))
        click.echo()

    out = Path(output_dir)
    paths = save_essay_artifacts(dialogue, out)
    click.echo(f"Script generated in {elapsed:.1f}s ({len(dialogue)} turns)")
    click.echo(f"  JSON: {paths['json']}")
    click.echo(f"  Text: {paths['text']}")


@essay.command("tts")
@click.option(
    "--script",
    "script_path",
    required=True,
    help="Path to podcast_script.json",
)
@click.option(
    "--output",
    "output_path",
    default=None,
    help="MP3 output path (default: same dir as script)",
)
def essay_tts(script_path: str, output_path: str | None):
    """Generate MP3 from a podcast script via ByteDance TTS.

    Runs short-turn auto-fix and audio linting before TTS. Saves per-turn
    segments to a segments/ subdirectory for later patching. Stitches the
    final MP3 with essay intro/outro music (5s crossfade).
    """
    import json

    from newsbot.essay.tts import generate_essay_audio
    from newsbot.research.podcast_script import fix_short_turns, lint_audio_number_issues

    script = Path(script_path)
    if not script.exists():
        raise click.ClickException(f"Script not found: {script}")

    # Preview fixes/warnings before TTS runs
    dialogue = json.loads(script.read_text(encoding="utf-8"))
    _, short_fixes = fix_short_turns(dialogue, speaker_key="host")
    warnings = lint_audio_number_issues(dialogue)

    if short_fixes or warnings:
        click.echo("\n── Audio review ──")
        for fix in short_fixes:
            click.echo(click.style(f"  FIXED: {fix}", fg="green"))
        for warning in warnings:
            click.echo(click.style(f"  WARN:  {warning}", fg="yellow"))
        click.echo()

    output = Path(output_path) if output_path else script.parent / "podcast.mp3"
    asyncio.run(generate_essay_audio(script, output))
    click.echo(f"Audio: {output}")


@essay.command("patch")
@click.option(
    "--dir",
    "essay_dir",
    required=True,
    help="Path to essay directory (with segments/)",
)
@click.option(
    "--turns",
    required=True,
    help="Comma-separated turn indices to regenerate (0-based), e.g. '5,12'",
)
def essay_patch(essay_dir: str, turns: str):
    """Regenerate specific turns and re-stitch the full podcast.

    Re-runs ByteDance TTS only for the specified turns, overwrites their
    segment files, then re-stitches all segments with intro/outro music.
    Requires a prior 'essay tts' run (segments/ directory must exist).

    Example: newsbot essay patch --dir data/output/essays/my-topic --turns 5,12
    """
    from newsbot.essay.tts import patch_essay_audio

    turn_indices = [int(t.strip()) for t in turns.split(",")]
    result = asyncio.run(patch_essay_audio(Path(essay_dir), turn_indices))
    click.echo(f"Patched turns {turn_indices} → {result}")


@essay.command("publish")
@click.option(
    "--dir",
    "essay_dir",
    required=True,
    help="Path to essay directory (with summary.txt, podcast.mp3, podcast_script.json)",
)
@click.option(
    "--output-dir",
    default="data/output",
    help="Site output directory",
)
@click.option(
    "--audio-url",
    default=None,
    help="External audio URL (e.g. Pinecast). Skips local MP3 copy.",
)
def essay_publish(essay_dir: str, output_dir: str, audio_url: str | None):
    """Publish an essay episode to the site (此论 section).

    Writes HTML + metadata to data/output/research/. Run 'newsbot deploy'
    afterwards to push to the live site.
    """
    from newsbot.distribute.static_site import publish_essay_episode, publish_index

    entry = publish_essay_episode(
        Path(essay_dir),
        Path(output_dir),
        audio_url=audio_url,
    )
    publish_index(Path(output_dir))
    click.echo(f"Published: research/{entry.url_slug}.html")
    click.echo(f"Title: {entry.title}")


# ── Glossary commands

@cli.group()
def glossary():
    """Manage the proper noun glossary."""
    pass


@glossary.command("suggest")
@click.option("--region", default=settings.default_region, help="Region slug")
@click.option("--min-count", default=2, show_default=True, help="Min times seen to include")
@click.option("--apply", is_flag=True, default=False, help="Write suggestions into glossary file")
def glossary_suggest(region: str, min_count: int, apply: bool):
    """Suggest glossary entries for frequent unknown proper nouns.

    Queries the DB for proper nouns seen at least MIN_COUNT times but missing
    from the glossary, asks the LLM to translate them, and either prints
    suggestions or applies them directly with --apply.
    """
    from newsbot.glossary_suggest import apply_suggestions, suggest_glossary_entries

    glossary_path = (
        Path(__file__).parent / "data" / f"glossary_{region}.json"
    )
    if not glossary_path.exists():
        raise click.ClickException(f"No glossary file found for region: {region}")

    with Database(settings.db_path) as db:
        rows = db.get_frequent_unknown_nouns(region, min_count=min_count)

    if not rows:
        click.echo("No frequent unknown nouns found.")
        return

    names = [r["name"] for r in rows]
    click.echo(f"Found {len(names)} unknown nouns (seen ≥{min_count}x): {', '.join(names)}")
    click.echo("Querying LLM for suggestions...")

    suggestions = suggest_glossary_entries(names)
    if not suggestions:
        click.echo("LLM returned no confident suggestions.")
        return

    if apply:
        added = apply_suggestions(glossary_path, suggestions)
        click.echo(f"Added {added} new entries to {glossary_path.name}.")
    else:
        click.echo("\nSuggested entries (run with --apply to write):")
        for s in suggestions:
            click.echo(f"  [{s['category']}] {s['name']} → zh={s['zh']!r}, tag={s['tag']!r}")


if __name__ == "__main__":
    cli()
