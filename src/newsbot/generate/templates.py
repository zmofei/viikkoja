"""Jinja2 template environment, filters, and quotes."""

import html
import json
import random
import re
from pathlib import Path

import jinja2

TEMPLATE_DIR = Path(__file__).parent / "templates"

# ── Section icons (shared across all templates)
DAILY_ICON = "📻"
MORNING_ICON = "🌞"
EVENING_ICON = "🌙"


# ── Markdown utilities


def bold_to_strong(text: str) -> str:
    """Convert **bold** markdown to <strong> HTML tags."""
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)


def strip_bold(text: str) -> str:
    """Strip **bold** markdown, keeping the inner text."""
    return re.sub(r"\*\*(.+?)\*\*", r"\1", text)


# ── Quotes
_QUOTES_PATH = Path(__file__).parent.parent / "data" / "quotes.json"
_quotes_cache: list[dict] = []


def get_random_quote() -> dict:
    """Return a random quote from the curated collection."""
    global _quotes_cache
    if not _quotes_cache:
        with open(_QUOTES_PATH, encoding="utf-8") as f:
            _quotes_cache = json.load(f)
    return random.choice(_quotes_cache)


def date_seeded_rng(d) -> random.Random:
    """Return a Random instance seeded by date (deterministic per day)."""
    return random.Random(d.toordinal())


def date_seeded_choice(d, options: list):
    """Pick a deterministic-random item from options, seeded by date."""
    return date_seeded_rng(d).choice(options)


def get_template_env() -> jinja2.Environment:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=jinja2.select_autoescape(["html"]),
    )
    env.filters["md_to_html"] = _md_to_html
    env.filters["article_md_to_html"] = _article_md_to_html
    env.filters["md_to_email_html"] = _md_to_email_html
    env.filters["md_to_wechat_html"] = _md_to_wechat_html
    env.filters["weekday_zh"] = _weekday_zh
    env.filters["weekday_en"] = _weekday_en
    env.filters["clean_source"] = _clean_source
    env.filters["date_dm"] = _date_dm
    env.filters["date_dmy"] = _date_dmy
    env.globals["daily_icon"] = DAILY_ICON
    env.globals["morning_icon"] = MORNING_ICON
    env.globals["evening_icon"] = EVENING_ICON
    return env


def get_xml_template_env() -> jinja2.Environment:
    """Template env for XML/RSS feeds (no autoescape)."""
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=False,
    )


def _weekday_zh(d) -> str:
    days = ["一", "二", "三", "四", "五", "六", "日"]
    return f"周{days[d.weekday()]}"


def _weekday_en(d) -> str:
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    return days[d.weekday()]


def _date_dm(d) -> str:
    return d.strftime("%d-%m")


def _date_dmy(d) -> str:
    return d.strftime("%d-%m-%Y")


def _clean_source(name: str) -> str:
    """Strip language suffixes like (EN), (FI) from source names."""
    return re.sub(r"\s*\([A-Z]{2}\)$", "", name)


def _md_to_html(text: str) -> str:
    """Convert highlights markdown (title + body) to structured HTML cards."""
    # Split into items by numbered list pattern
    parts = re.split(r"(?:^|\n+)\d+\.\s+", text.strip())
    # First part is preamble (before "1."), rest are list items
    preamble = parts[0].strip() if parts else ""
    items = parts[1:] if len(parts) > 1 else []

    html_lines = []
    if preamble:
        html_lines.append(f"<p>{bold_to_strong(preamble)}</p>")

    for item in items:
        lines = item.strip().split("\n", 1)
        title = lines[0].strip()
        body = lines[1].strip() if len(lines) > 1 else ""

        title = bold_to_strong(title)
        title = re.sub(
            r"\[(.+?)\]\((.+?)\)",
            r'<a href="\2" target="_blank">\1</a>',
            title,
        )

        html_lines.append('<div class="hl-card">')
        html_lines.append('  <div class="hl-content">')
        html_lines.append(f'    <div class="hl-title">{title}</div>')
        if body:
            body = body.replace("\n", " ")
            body = bold_to_strong(body)
            body = re.sub(
                r"\[(.+?)\]\((.+?)\)",
                r'<a href="\2" target="_blank">\1</a>',
                body,
            )
            html_lines.append(f'    <div class="hl-body">{body}</div>')
        html_lines.append('  </div>')
        html_lines.append('</div>')

    return "\n".join(html_lines)


def _article_md_to_html(text: str, sources: list[dict] | None = None) -> str:
    """Convert long-form markdown to simple article HTML."""
    lines = text.strip().splitlines()
    blocks: list[str] = []
    source_map = _research_source_map(sources)
    first_paragraph_rendered = False
    i = 0

    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.+)$", line)
        if heading:
            level = min(len(heading.group(1)), 6)
            blocks.append(
                f"<h{level}>{_render_article_inline(heading.group(2), source_map)}</h{level}>"
            )
            i += 1
            continue

        if re.match(r"^\d+\.\s+", line):
            items = []
            while i < len(lines):
                current = lines[i].strip()
                item = re.match(r"^\d+\.\s+(.+)$", current)
                if not item:
                    break
                items.append(f"<li>{_render_article_inline(item.group(1), source_map)}</li>")
                i += 1
            blocks.append("<ol>\n" + "\n".join(items) + "\n</ol>")
            continue

        if re.match(r"^[-*]\s+", line):
            items = []
            while i < len(lines):
                current = lines[i].strip()
                item = re.match(r"^[-*]\s+(.+)$", current)
                if not item:
                    break
                items.append(f"<li>{_render_article_inline(item.group(1), source_map)}</li>")
                i += 1
            blocks.append("<ul>\n" + "\n".join(items) + "\n</ul>")
            continue

        if line.startswith(">"):
            quotes = []
            while i < len(lines):
                current = lines[i].strip()
                if not current.startswith(">"):
                    break
                quotes.append(current.lstrip(">").strip())
                i += 1
            quote_html = "</p><p>".join(
                _render_article_inline(part, source_map) for part in quotes if part
            )
            blocks.append(f"<blockquote><p>{quote_html}</p></blockquote>")
            continue

        paragraph_lines = [line]
        i += 1
        while i < len(lines):
            current = lines[i].strip()
            if not current:
                break
            if re.match(r"^(#{1,6})\s+.+$", current):
                break
            if re.match(r"^\d+\.\s+", current):
                break
            if re.match(r"^[-*]\s+", current):
                break
            if current.startswith(">"):
                break
            paragraph_lines.append(current)
            i += 1
        paragraph_text = " ".join(paragraph_lines)
        if not first_paragraph_rendered:
            paragraph_text = _strip_inline_citation_clusters(paragraph_text)
            first_paragraph_rendered = True
        blocks.append(f"<p>{_render_article_inline(paragraph_text, source_map)}</p>")

    return "\n".join(blocks)


def _render_article_inline(text: str, source_map: dict[int, dict] | None = None) -> str:
    rendered: list[str] = []
    cursor = 0
    link_pattern = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")

    for match in link_pattern.finditer(text):
        rendered.append(_render_article_segment(text[cursor:match.start()], source_map))
        label = _render_article_segment(match.group(1), source_map)
        href = html.escape(match.group(2), quote=True)
        rendered.append(f'<a href="{href}" target="_blank" rel="noopener">{label}</a>')
        cursor = match.end()

    rendered.append(_render_article_segment(text[cursor:], source_map))
    return "".join(rendered)


def _render_article_segment(text: str, source_map: dict[int, dict] | None = None) -> str:
    rendered: list[str] = []
    cursor = 0
    citation_pattern = re.compile(r"(?:\[(?:\d+(?:\s*,\s*\d+)*)\])+")

    for match in citation_pattern.finditer(text):
        rendered.append(_render_article_bold(text[cursor:match.start()]))
        rendered.append(_render_article_citations(match.group(0), source_map))
        cursor = match.end()

    rendered.append(_render_article_bold(text[cursor:]))
    return "".join(rendered)


def _render_article_citations(cluster: str, source_map: dict[int, dict] | None = None) -> str:
    if not source_map:
        return html.escape(cluster)

    rendered: list[str] = []
    for raw_number in re.findall(r"\d+", cluster):
        number = int(raw_number)
        source = source_map.get(number)
        label = f"[{number}]"
        if not source:
            rendered.append(html.escape(label))
            continue
        href = html.escape(str(source["url"]), quote=True)
        rendered.append(
            f'<a href="{href}" target="_blank" rel="noopener">{html.escape(label)}</a>'
        )
    return "".join(rendered)


def _render_article_bold(text: str) -> str:
    rendered: list[str] = []
    cursor = 0
    bold_pattern = re.compile(r"\*\*(.+?)\*\*")

    for match in bold_pattern.finditer(text):
        rendered.append(html.escape(text[cursor:match.start()]))
        rendered.append(f"<strong>{html.escape(match.group(1))}</strong>")
        cursor = match.end()

    rendered.append(html.escape(text[cursor:]))
    return "".join(rendered)


def _research_source_map(sources: list[dict] | None) -> dict[int, dict]:
    if not sources:
        return {}

    return {
        index: source
        for index, source in enumerate(sources, start=1)
        if isinstance(source, dict) and source.get("url")
    }


def _strip_inline_citation_clusters(text: str) -> str:
    text = re.sub(r"(?:\[(?:\d+(?:\s*,\s*\d+)*)\])+", "", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def _md_to_email_html(text: str) -> str:
    """Convert highlights markdown (title + body) to email-safe HTML."""
    parts = re.split(r"(?:^|\n+)\d+\.\s+", text.strip())
    preamble = parts[0].strip() if parts else ""
    items = parts[1:] if len(parts) > 1 else []

    circled = "①②③④⑤⑥⑦⑧⑨⑩"
    link_style = 'color: #1a73e8; text-decoration: none;'

    html_lines = []
    if preamble:
        html_lines.append(f"<p>{bold_to_strong(preamble)}</p>")

    for i, item in enumerate(items):
        lines = item.strip().split("\n", 1)
        title = lines[0].strip()
        body = lines[1].strip() if len(lines) > 1 else ""

        title = bold_to_strong(title)
        title = re.sub(
            r"\[(.+?)\]\((.+?)\)",
            rf'<a href="\2" target="_blank" style="{link_style}">\1</a>',
            title,
        )

        num = circled[i] if i < len(circled) else f"{i + 1}"
        html_lines.append(
            f'<p style="margin: 0 0 2px; line-height: 1.6;">'
            f'<span style="color: #2563eb; font-weight: 700;">{num}</span> {title}</p>'
        )
        if body:
            body = body.replace("\n", " ")
            body = bold_to_strong(body)
            body = re.sub(
                r"\[(.+?)\]\((.+?)\)",
                rf'<a href="\2" target="_blank" style="{link_style}">\1</a>',
                body,
            )
            html_lines.append(
                f'<p style="margin: 0 0 14px; line-height: 1.8; color: #555; '
                f'font-size: 14px; padding-left: 22px;">{body}</p>'
            )

    return "\n".join(html_lines)


def _md_to_wechat_html(text: str) -> str:
    """Convert highlights markdown to WeChat-safe HTML (inline styles only)."""
    parts = re.split(r"(?:^|\n+)\d+\.\s+", text.strip())
    preamble = parts[0].strip() if parts else ""
    items = parts[1:] if len(parts) > 1 else []

    circled = "①②③④⑤⑥⑦⑧⑨⑩"
    link_style = "color: #1a73e8; text-decoration: none;"

    html_lines = []
    if preamble:
        html_lines.append(f"<p>{bold_to_strong(preamble)}</p>")

    for i, item in enumerate(items):
        lines = item.strip().split("\n", 1)
        title = lines[0].strip()
        body = lines[1].strip() if len(lines) > 1 else ""

        title = bold_to_strong(title)
        title = re.sub(
            r"\[(.+?)\]\((.+?)\)",
            rf'<a href="\2" style="{link_style}">\1</a>',
            title,
        )

        num = circled[i] if i < len(circled) else f"{i + 1}"
        html_lines.append(
            f'<p style="margin: 0 0 4px; line-height: 1.7; font-size: 15px;">'
            f'<strong style="color: #d35400;">{num}</strong> {title}</p>'
        )
        if body:
            body = body.replace("\n", " ")
            body = bold_to_strong(body)
            body = re.sub(
                r"\[(.+?)\]\((.+?)\)",
                rf'<a href="\2" style="{link_style}">\1</a>',
                body,
            )
            html_lines.append(
                f'<p style="margin: 0 0 16px; line-height: 1.8; color: #666; '
                f'font-size: 14px; padding-left: 22px;">{body}</p>'
            )

    return "\n".join(html_lines)
