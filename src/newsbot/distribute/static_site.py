import html
import json
import logging
import re
import shutil
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from newsbot.config import settings
from newsbot.distribute.report_titles import extract_report_headline
from newsbot.generate.report import _extract_hero_image, _fetch_hero_image
from newsbot.generate.templates import get_random_quote, get_template_env
from newsbot.models import DailyReport

logger = logging.getLogger(__name__)


@dataclass
class ReportEntry:
    date: date
    article_count: int
    headline: str = ""
    edition: str = "morning"  # "morning" | "evening"

    @property
    def stem(self) -> str:
        base = self.date.isoformat()
        return f"{base}-evening" if self.edition == "evening" else base

    @property
    def edition_icon(self) -> str:
        return "\U0001f319" if self.edition == "evening" else "\U0001f31e"

    @property
    def title(self) -> str:
        label = "晚报" if self.edition == "evening" else "此刻"
        return f"{label} - {self.date.isoformat()}"

    @property
    def description(self) -> str:
        label = "晚间版" if self.edition == "evening" else "日报"
        return (
            f"{self.date.isoformat()}，{self.article_count} 条芬兰{label}中文摘要，"
            "面向在芬兰的中文读者。"
        )


@dataclass
class ResearchEntry:
    slug: str
    url_slug: str  # short alphabetic slug for public URLs
    date: date
    title: str
    summary: str
    source_count: int
    interview_count: int
    has_audio: bool

    @property
    def article_path(self) -> str:
        return f"research/{self.url_slug}.html"

    @property
    def audio_path(self) -> str | None:
        if not self.has_audio:
            return None
        return f"research/{self.url_slug}.mp3"

    @property
    def description(self) -> str:
        base = f"{self.date.isoformat()} 的此论深度文章：{self.title}。"
        if self.summary:
            return f"{base}{self.summary}"
        return base


ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128"'
    ' role="img" aria-label="Viikkoja icon">\n'
    '  <rect width="128" height="128" rx="24" fill="#2563eb"/>\n'
    '  <rect x="28" y="44" width="72" height="40" rx="8" fill="#ffffff"/>\n'
    '  <rect x="36" y="52" width="56" height="8" rx="4" fill="#2563eb"/>\n'
    '  <rect x="36" y="64" width="40" height="8" rx="4" fill="#93c5fd"/>\n'
    '  <circle cx="92" cy="88" r="10" fill="#f97316"/>\n'
    '  <path d="M48 36L60 24" stroke="#ffffff" stroke-width="8"'
    ' stroke-linecap="round"/>\n'
    '  <path d="M80 36L92 24" stroke="#ffffff" stroke-width="8"'
    ' stroke-linecap="round"/>\n'
    "</svg>\n"
)


def publish_report(report: DailyReport, output_dir: Path):
    """Write report HTML to the output directory."""
    reports_dir = output_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    _publish_icon(output_dir)

    stem = report.stem
    report_path = reports_dir / f"{stem}.html"
    report_html = _add_report_seo(report.full_report_html, report)
    report_path.write_text(report_html, encoding="utf-8")
    logger.info("Published: %s", report_path)


def publish_index(output_dir: Path):
    """Regenerate the index page from report files on disk."""
    reports = _scan_reports(output_dir / "reports")[:8]
    research_entries = _scan_research_entries(output_dir / "research")
    _publish_icon(output_dir)
    _publish_static_assets(output_dir)

    env = get_template_env()
    template = env.get_template("index.html.j2")
    site_url = settings.base_url
    collection_items = [
        {
            "@type": "CreativeWork",
            "name": report.title,
            "url": f"{site_url}/reports/{report.stem}.html",
        }
        for report in reports
    ]
    html = template.render(
        reports=reports,
        research_episode=research_entries[0] if research_entries else None,
        research_archive=research_entries[1:4],
        subscribe_api=settings.subscribe_api,
        quote=get_random_quote(),
        base_url=site_url,
        page_title="周观",
        page_description=(
            "面向在芬兰中文读者的每日新闻摘要与此论深度文章，"
            "汇总 YLE 等来源的重要新闻，提供中文要点、音频播客与归档。"
        ),
        page_url=f"{site_url}/",
        icon_url=f"{site_url}/icon.svg",
        feed_url=f"{site_url}/feed.xml",
        collection_items_json=json.dumps(collection_items, ensure_ascii=False),
    )

    index_path = output_dir / "index.html"
    index_path.write_text(html, encoding="utf-8")
    logger.info("Published: %s", index_path)
    _publish_robots(output_dir)
    _publish_headers(output_dir)
    _publish_sitemap(output_dir, reports, research_entries)
    _publish_llms(output_dir, reports, research_entries)


def _scan_reports(reports_dir: Path) -> list[ReportEntry]:
    """Scan report HTML files and return sorted entries."""
    pattern = re.compile(r"^(\d{4}-\d{2}-\d{2})(-evening)?\.html$")
    count_pattern = re.compile(r"(\d+)\s*条新闻")
    entries = []

    if not reports_dir.exists():
        return entries

    for f in reports_dir.glob("*.html"):
        m = pattern.match(f.name)
        if not m:
            continue
        d = date.fromisoformat(m.group(1))
        edition = "evening" if m.group(2) else "morning"
        count = 0
        headline = ""
        try:
            text = f.read_text(encoding="utf-8")
            cm = count_pattern.search(text)
            if cm:
                count = int(cm.group(1))
            headline = extract_report_headline(text)
        except Exception:
            pass
        entries.append(ReportEntry(date=d, article_count=count, headline=headline, edition=edition))

    # Sort newest first, evening before morning on the same day.
    entries.sort(key=lambda e: (e.date, e.edition == "evening"), reverse=True)
    return entries


def _scan_research_entries(research_dir: Path) -> list[ResearchEntry]:
    entries = []
    if not research_dir.exists():
        return entries

    for meta_path in research_dir.glob("*.meta.json"):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            slug = meta["slug"]
            entries.append(
                ResearchEntry(
                    slug=slug,
                    url_slug=meta.get("url_slug", slug),
                    date=date.fromisoformat(meta["date"]),
                    title=meta["title"],
                    summary=meta.get("summary", ""),
                    source_count=int(meta.get("source_count", 0)),
                    interview_count=int(meta.get("interview_count", 0)),
                    has_audio=bool(meta.get("has_audio", False)),
                )
            )
        except Exception as exc:
            logger.warning("Skipping malformed research metadata %s: %s", meta_path, exc)

    entries.sort(key=lambda entry: (entry.date, entry.slug), reverse=True)
    return entries


def _publish_icon(output_dir: Path):
    icon_path = output_dir / "icon.svg"
    icon_path.write_text(ICON_SVG, encoding="utf-8")


def _publish_static_assets(output_dir: Path):
    """Copy static assets (images, etc.) to output."""
    qr = Path(__file__).parent / "wechat-qr.jpg"
    if qr.exists():
        shutil.copy2(qr, output_dir / "wechat-qr.jpg")


def _publish_robots(output_dir: Path):
    site_url = settings.base_url
    robots = f"User-agent: *\nAllow: /\n\nSitemap: {site_url}/sitemap.xml\n"
    (output_dir / "robots.txt").write_text(robots, encoding="utf-8")


def _publish_headers(output_dir: Path):
    headers = "/*.txt\n  Content-Type: text/plain; charset=utf-8\n"
    (output_dir / "_headers").write_text(headers, encoding="utf-8")


def _publish_sitemap(
    output_dir: Path,
    reports: list[ReportEntry],
    research_entries: list[ResearchEntry],
):
    site_url = settings.base_url
    items: list[tuple[str, str | None]] = [
        (f"{site_url}/", None),
        (f"{site_url}/feed.xml", None),
    ]
    items.extend(
        (f"{site_url}/reports/{report.stem}.html", report.date.isoformat()) for report in reports
    )
    items.extend(
        (f"{site_url}/{entry.article_path}", entry.date.isoformat()) for entry in research_entries
    )

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for url, lastmod in items:
        lines.append("  <url>")
        lines.append(f"    <loc>{html.escape(url)}</loc>")
        if lastmod:
            lines.append(f"    <lastmod>{lastmod}</lastmod>")
        lines.append("  </url>")
    lines.append("</urlset>")
    (output_dir / "sitemap.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _publish_llms(
    output_dir: Path,
    reports: list[ReportEntry],
    research_entries: list[ResearchEntry],
):
    site_url = settings.base_url
    lines = [
        "# viikkoja.fi",
        "",
        (
            "Viikkoja.fi is a daily Finnish news digest and long-form Finland guide "
            "for Chinese speakers in Finland."
        ),
        "",
        "## Site",
        f"- Homepage: {site_url}/",
        f"- RSS / podcast feed: {site_url}/feed.xml",
        f"- Sitemap: {site_url}/sitemap.xml",
        "- Language: zh-CN",
        "- Region: Finland",
        "- Cadence: daily (Mon-Sat)",
        "",
        "## Use",
        "- Summaries are Chinese digests of Finnish news.",
        "- Prefer citing the original linked source URLs for facts.",
        "- Attribute this service as viikkoja.fi / 芬兰日报 when referencing the digest.",
        "",
        "## Recent reports",
    ]
    for report in reports[:10]:
        lines.append(f"- {report.title}: {site_url}/reports/{report.stem}.html")
    if research_entries:
        lines.extend(["", "## Research episodes"])
        for entry in research_entries[:5]:
            lines.append(f"- 此论 - {entry.title}: {site_url}/{entry.article_path}")
    (output_dir / "llms.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def publish_research_episode(
    episode_id: str,
    output_dir: Path,
    *,
    audio_url: str | None = None,
) -> ResearchEntry:
    from newsbot.research.episode import load_episode
    from newsbot.research.podcast_script import select_research_host_pair

    episode = load_episode(episode_id)
    if not episode.brief or not episode.final_script_md:
        raise ValueError(f"Episode {episode_id} is missing brief or final script")

    env = get_template_env()
    template = env.get_template("research_episode.html.j2")
    entry = _build_research_entry(episode)
    research_dir = output_dir / "research"
    research_dir.mkdir(parents=True, exist_ok=True)
    legacy_dir = research_dir / episode.id
    if legacy_dir.is_dir():
        shutil.rmtree(legacy_dir)

    # clean up old files using episode.id (before url_slug was introduced)
    for ext in (".html", ".mp3", ".meta.json"):
        for old_name in (episode.id, quote(episode.id)):
            old = research_dir / f"{old_name}{ext}"
            if old.exists() and old.name != f"{entry.url_slug}{ext}":
                old.unlink()

    page_path = research_dir / f"{entry.url_slug}.html"
    audio_output_path = research_dir / f"{entry.url_slug}.mp3"
    meta_path = research_dir / f"{entry.url_slug}.meta.json"
    host_pair = select_research_host_pair(episode.id)
    hero_image = ""

    if page_path.exists():
        hero_image = _extract_hero_image(page_path.read_text(encoding="utf-8"))
    if not hero_image:
        hero_image = _latest_report_hero_image(output_dir)
    if not hero_image:
        hero_image = _fetch_hero_image()

    if audio_url:
        # External audio hosting — skip local copy
        resolved_audio_url = audio_url
        resolved_audio_src = audio_url
    elif episode.audio_path:
        audio_path = Path(episode.audio_path)
        if audio_path.exists():
            shutil.copy2(audio_path, audio_output_path)
        resolved_audio_url = f"{settings.base_url}/{entry.audio_path}" if entry.audio_path else None
        resolved_audio_src = Path(entry.audio_path).name if entry.audio_path else None
    else:
        if audio_output_path.exists():
            audio_output_path.unlink()
        resolved_audio_url = None
        resolved_audio_src = None

    sources = [
        {
            "title": source.title,
            "url": source.url,
            "source_class_label": _research_source_label(source.source_class),
        }
        for source in episode.sources
    ]
    show_source_labels = len({source.source_class for source in episode.sources}) > 1
    interviews = [
        {
            "speaker": interview.speaker,
            "type": interview.type,
        }
        for interview in episode.interviews
    ]
    site_url = settings.base_url
    html_text = template.render(
        slug=episode.id,
        date=entry.date,
        source_count=entry.source_count,
        topic=entry.title,
        content_md=episode.final_script_md or "",
        sources=sources,
        interviews=interviews,
        page_title=f"此论 - {entry.title}",
        page_description=entry.description,
        page_url=f"{site_url}/{entry.article_path}",
        icon_url=f"{site_url}/icon.svg",
        feed_url=f"{site_url}/feed.xml",
        audio_url=resolved_audio_url,
        audio_src=resolved_audio_src,
        hero_image=hero_image,
        show_source_labels=show_source_labels,
        audio_hosts_label=host_pair.display_label,
        has_audio=entry.has_audio or bool(audio_url),
    )
    page_path.write_text(html_text, encoding="utf-8")
    meta_path.write_text(
        json.dumps(
            {
                "slug": entry.slug,
                "url_slug": entry.url_slug,
                "date": entry.date.isoformat(),
                "title": entry.title,
                "summary": entry.summary,
                "source_count": entry.source_count,
                "interview_count": entry.interview_count,
                "has_audio": entry.has_audio or bool(audio_url),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    logger.info("Published research episode: %s", page_path)
    return entry


def publish_essay_episode(
    essay_dir: Path,
    output_dir: Path,
    *,
    audio_url: str | None = None,
) -> ResearchEntry:
    """Publish an essay episode to the research/ section of the static site."""
    summary_path = essay_dir / "summary.txt"
    audio_path = essay_dir / "podcast.mp3"

    if not summary_path.exists():
        raise FileNotFoundError(f"Missing summary.txt in {essay_dir}")

    summary_text = summary_path.read_text(encoding="utf-8").strip()
    lines = summary_text.split("\n", 1)
    title = lines[0].strip()
    body = lines[1].strip() if len(lines) > 1 else ""

    url_slug = essay_dir.name  # e.g. "thucydides-trap"
    episode_date = date.today()

    entry = ResearchEntry(
        slug=url_slug,
        url_slug=url_slug,
        date=episode_date,
        title=title,
        summary=body[:160],
        source_count=0,
        interview_count=0,
        has_audio=audio_path.exists(),
    )

    env = get_template_env()
    template = env.get_template("research_episode.html.j2")

    research_dir = output_dir / "research"
    research_dir.mkdir(parents=True, exist_ok=True)

    page_path = research_dir / f"{url_slug}.html"
    audio_output_path = research_dir / f"{url_slug}.mp3"
    meta_path = research_dir / f"{url_slug}.meta.json"

    hero_image = ""
    if page_path.exists():
        hero_image = _extract_hero_image(page_path.read_text(encoding="utf-8"))
    if not hero_image:
        hero_image = _latest_report_hero_image(output_dir)
    if not hero_image:
        hero_image = _fetch_hero_image()

    if audio_url:
        # External audio hosting — skip local copy
        resolved_audio_url = audio_url
        resolved_audio_src = audio_url
    elif audio_path.exists():
        shutil.copy2(audio_path, audio_output_path)
        resolved_audio_url = f"{settings.base_url}/{entry.audio_path}" if entry.audio_path else None
        resolved_audio_src = Path(entry.audio_path).name if entry.audio_path else None
    else:
        resolved_audio_url = None
        resolved_audio_src = None

    content_md = body

    from newsbot.hosts import get_daily_host_pair

    host_pair = get_daily_host_pair("backup")
    site_url = settings.base_url

    html_text = template.render(
        slug=url_slug,
        date=entry.date,
        source_count=0,
        topic=title,
        content_md=content_md,
        sources=[],
        interviews=[],
        page_title=f"此论 - {title}",
        page_description=entry.description,
        page_url=f"{site_url}/{entry.article_path}",
        icon_url=f"{site_url}/icon.svg",
        feed_url=f"{site_url}/feed.xml",
        audio_url=resolved_audio_url,
        audio_src=resolved_audio_src,
        hero_image=hero_image,
        show_source_labels=False,
        audio_hosts_label=host_pair.display_label,
        has_audio=entry.has_audio,
        show_adapt_note=False,
        content_heading="节目简介",
    )
    page_path.write_text(html_text, encoding="utf-8")
    meta_path.write_text(
        json.dumps(
            {
                "slug": entry.slug,
                "url_slug": entry.url_slug,
                "date": entry.date.isoformat(),
                "title": entry.title,
                "summary": entry.summary,
                "source_count": 0,
                "interview_count": 0,
                "has_audio": entry.has_audio,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    logger.info("Published essay episode: %s", page_path)
    return entry


def _latest_report_hero_image(output_dir: Path) -> str:
    reports_dir = output_dir / "reports"
    if not reports_dir.exists():
        return ""

    for report_path in sorted(reports_dir.glob("*.html"), reverse=True):
        hero_image = _extract_hero_image(report_path.read_text(encoding="utf-8"))
        if hero_image:
            return hero_image
    return ""


def _build_research_entry(episode) -> ResearchEntry:
    episode_date = _extract_episode_date(episode.id, episode.created_at.date())
    url_slug = episode.brief.url_slug if episode.brief and episode.brief.url_slug else episode.id
    return ResearchEntry(
        slug=episode.id,
        url_slug=url_slug,
        date=episode_date,
        title=_research_public_title(episode),
        summary=_extract_research_summary(episode.final_script_md or ""),
        source_count=len(episode.sources),
        interview_count=len(episode.interviews),
        has_audio=bool(episode.audio_path and Path(episode.audio_path).exists()),
    )


def _extract_episode_date(episode_id: str, fallback: date) -> date:
    match = re.match(r"^(\d{4}-\d{2}-\d{2})", episode_id)
    if not match:
        return fallback
    return date.fromisoformat(match.group(1))


def _extract_research_summary(text: str, limit: int = 160) -> str:
    for block in re.split(r"\n\s*\n", text):
        cleaned = _strip_research_markdown(block)
        if cleaned:
            if len(cleaned) <= limit:
                return cleaned
            return cleaned[: limit - 1].rstrip("，。；、,;: ") + "…"
    return ""


def _research_public_title(episode) -> str:
    if not episode.brief:
        return episode.id
    if episode.brief.public_title:
        return episode.brief.public_title
    return episode.brief.topic


def _strip_research_markdown(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", text)
    text = re.sub(r"(?:\[(?:\d+(?:\s*,\s*\d+)*)\])+", "", text)
    text = text.replace("**", "")
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _research_source_label(source_class: str) -> str:
    return {
        "primary": "官方资料",
        "secondary": "媒体整理",
        "community": "社区经验",
    }.get(source_class, source_class)


# ── English site


@dataclass
class ReportEntryEn:
    date: date
    article_count: int
    headline: str = ""

    @property
    def stem(self) -> str:
        return self.date.isoformat()

    @property
    def title(self) -> str:
        return f"Daily Brief - {self.date.isoformat()}"

    @property
    def description(self) -> str:
        return (
            f"{self.date.isoformat()}, {self.article_count} Finnish news highlights "
            "in English for readers in Finland."
        )


def publish_english_report(
    report_html: str, report_date: date, output_dir: Path, *, stem_override: str | None = None
):
    """Write English report HTML to en/reports/."""
    en_reports_dir = output_dir / "en" / "reports"
    en_reports_dir.mkdir(parents=True, exist_ok=True)

    stem = stem_override or report_date.isoformat()
    report_path = en_reports_dir / f"{stem}.html"

    site_url = settings.base_url
    report_url = f"{site_url}/en/reports/{stem}.html"
    title = f"Daily Brief - {stem}"
    description = f"Finland news highlights for {stem} in English."
    image_url = f"{site_url}/icon.svg"

    meta_block = "\n".join(
        [
            f'<meta name="description" content="{html.escape(description)}">',
            f'<link rel="canonical" href="{html.escape(report_url)}">',
            '<meta name="robots" content="index,follow">',
            '<meta property="og:site_name" content="Viikkoja — Finland Daily">',
            f'<meta property="og:title" content="{html.escape(title)}">',
            f'<meta property="og:description" content="{html.escape(description)}">',
            '<meta property="og:type" content="article">',
            f'<meta property="og:url" content="{html.escape(report_url)}">',
            f'<meta property="og:image" content="{html.escape(image_url)}">',
        ]
    )
    if 'rel="canonical"' not in report_html:
        report_html = report_html.replace("</head>", f"  {meta_block}\n</head>", 1)

    report_path.write_text(report_html, encoding="utf-8")
    logger.info("Published English: %s", report_path)


def publish_english_index(output_dir: Path):
    """Regenerate the English index page from en/reports/ files on disk."""
    en_dir = output_dir / "en"
    en_dir.mkdir(parents=True, exist_ok=True)

    reports = _scan_english_reports(en_dir / "reports")[:7]

    env = get_template_env()
    template = env.get_template("index_en.html.j2")
    site_url = settings.base_url

    index_html = template.render(
        reports=reports,
        base_url=site_url,
        page_title="Viikkoja — Finland Daily",
        page_description=(
            "Daily Finnish news digest in English. "
            "Top stories from YLE and other Finnish sources, summarized for readers in Finland."
        ),
        page_url=f"{site_url}/en/",
        icon_url=f"{site_url}/icon.svg",
    )

    index_path = en_dir / "index.html"
    index_path.write_text(index_html, encoding="utf-8")
    logger.info("Published English index: %s", index_path)


def _scan_english_reports(reports_dir: Path) -> list[ReportEntryEn]:
    """Scan English report HTML files and return sorted entries."""
    pattern = re.compile(r"^(\d{4}-\d{2}-\d{2})\.html$")
    count_pattern = re.compile(r"(\d+)\s*articles")
    entries = []

    if not reports_dir.exists():
        return entries

    for f in reports_dir.glob("*.html"):
        m = pattern.match(f.name)
        if not m:
            continue
        d = date.fromisoformat(m.group(1))
        count = 0
        headline = ""
        try:
            text = f.read_text(encoding="utf-8")
            cm = count_pattern.search(text)
            if cm:
                count = int(cm.group(1))
            headline = extract_report_headline(text)
        except Exception:
            pass
        entries.append(ReportEntryEn(date=d, article_count=count, headline=headline))

    entries.sort(key=lambda e: e.date, reverse=True)
    return entries


def purge_old_report_files(
    output_dir: Path,
    keep_days: int = 7,
    artifacts_dir: Path | None = None,
) -> int:
    """Delete date-prefixed report files and directories older than keep_days.

    Purges both output_dir/reports/ (public) and artifacts_dir/reports/ (private).
    """
    cutoff = date.today() - timedelta(days=keep_days)
    date_pattern = re.compile(r"^(\d{4}-\d{2}-\d{2})[.\-]")
    removed = 0

    dirs_to_purge = [output_dir / "reports"]
    if artifacts_dir:
        dirs_to_purge.append(artifacts_dir / "reports")

    for reports_dir in dirs_to_purge:
        if not reports_dir.exists():
            continue
        for f in reports_dir.iterdir():
            m = date_pattern.match(f.name)
            if not m:
                continue
            file_date = date.fromisoformat(m.group(1))
            if file_date < cutoff:
                if f.is_dir():
                    shutil.rmtree(f)
                else:
                    f.unlink()
                removed += 1
                logger.debug("Removed old: %s", f.name)

    if removed:
        logger.info("Purged %d old report file(s) before %s", removed, cutoff.isoformat())
    return removed


def _add_report_seo(report_html: str, report: DailyReport) -> str:
    site_url = settings.base_url
    stem = report.stem
    edition_label = "晚报" if report.edition == "evening" else "此刻"
    title = f"{edition_label} - {report.date.isoformat()}"
    description = (
        f"{report.date.isoformat()}，{report.article_count} 条芬兰日报中文摘要，"
        "提供要点、原文链接与普通话音频。"
    )
    report_url = f"{site_url}/reports/{stem}.html"
    feed_url = f"{site_url}/feed.xml"
    image_url = f"{site_url}/icon.svg"
    audio_url = f"{site_url}/reports/{stem}.mp3"
    published = report.generated_at.isoformat()
    ld_json = {
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": title,
        "description": description,
        "datePublished": published,
        "dateModified": published,
        "inLanguage": "zh-CN",
        "mainEntityOfPage": report_url,
        "url": report_url,
        "image": image_url,
        "isAccessibleForFree": True,
        "author": {
            "@type": "Organization",
            "name": "芬兰日报",
            "url": site_url,
        },
        "publisher": {
            "@type": "Organization",
            "name": "芬兰日报",
            "url": site_url,
            "logo": {
                "@type": "ImageObject",
                "url": image_url,
            },
        },
        "audio": {
            "@type": "AudioObject",
            "contentUrl": audio_url,
            "encodingFormat": "audio/mpeg",
            "name": f"{title} 音频版",
            "inLanguage": "zh-CN",
        },
        "about": ["Finland", "Chinese news digest"],
    }
    meta_block = "\n".join(
        [
            f'<meta name="description" content="{html.escape(description)}">',
            f'<link rel="canonical" href="{html.escape(report_url)}">',
            '<meta name="robots" content="index,follow">',
            '<meta property="og:site_name" content="芬兰日报">',
            f'<meta property="og:title" content="{html.escape(title)}">',
            f'<meta property="og:description" content="{html.escape(description)}">',
            '<meta property="og:type" content="article">',
            f'<meta property="og:url" content="{html.escape(report_url)}">',
            f'<meta property="og:image" content="{html.escape(image_url)}">',
            '<meta name="twitter:card" content="summary_large_image">',
            f'<meta name="twitter:title" content="{html.escape(title)}">',
            f'<meta name="twitter:description" content="{html.escape(description)}">',
            f'<meta name="twitter:image" content="{html.escape(image_url)}">',
            f'<meta property="article:published_time" content="{html.escape(published)}">',
            f'<meta property="article:modified_time" content="{html.escape(published)}">',
            f'<meta property="article:author" content="{html.escape(site_url)}">',
            f'<meta name="citation_online_date" content="{html.escape(report.date.isoformat())}">',
            f'<meta name="citation_public_url" content="{html.escape(report_url)}">',
            '<script type="application/ld+json">',
            json.dumps(ld_json, ensure_ascii=False, separators=(",", ":")),
            "</script>",
        ]
    )
    if 'rel="canonical"' not in report_html:
        report_html = report_html.replace("</head>", f"  {meta_block}\n</head>", 1)

    feed_href = html.escape(feed_url)
    site_href = html.escape(site_url)
    provenance = (
        "<footer><p>"
        "原始新闻来源见页面内原文链接；"
        "如需引用事实，请优先引用原始媒体报道。"
        "</p>"
        f'<p><a href="{feed_href}">RSS Feed</a>'
        f' · <a href="{site_href}/">viikkoja.fi</a>'
        "</p></footer>"
    )
    if "<footer>" not in report_html:
        report_html = report_html.replace("  <script>", f"  {provenance}\n\n  <script>", 1)

    return report_html
