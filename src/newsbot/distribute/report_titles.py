import html
import re
from datetime import date

_HIGHLIGHT_PATTERN = re.compile(r'class="hl-title">(.+?)</div>')


def strip_markdown_links(text: str) -> str:
    """Strip all markdown link syntax, bold markers, and bare refs from text."""
    # [[N]](url) → nothing (linked ref pattern from link_refs())
    text = re.sub(r"\[\[[\d,]+\]\]\([^)]*\)", "", text)
    # [N](url) → nothing (single-bracket ref links)
    text = re.sub(r"\[[\d,]+\]\([^)]*\)", "", text)
    # [text](url) → text (LLM-generated links wrapping content)
    text = re.sub(r"\[([^\[\]]*)\]\([^)]*\)", r"\1", text)
    # Safety net: orphaned ](url) fragments
    text = re.sub(r"\]\([^)]+\)", "", text)
    # Bold markers
    text = re.sub(r"\*\*", "", text)
    # Bare refs [1], [2,3]
    text = re.sub(r"\[[\d,]+\]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def extract_index_headline(hl_html: str) -> str:
    """Extract the short visible headline from one highlight title block."""
    strong_match = re.search(r"<strong>(.+?)</strong>", hl_html)
    if strong_match:
        prefix = re.sub(r"<[^>]+>", "", hl_html[: strong_match.start()])
        prefix = re.sub(r"\s*\[\d+\]", "", prefix).strip()
        title = html.unescape(strong_match.group(1).strip())
        return f"{prefix} {title}".strip()

    raw = re.sub(r"<[^>]+>", "", hl_html).strip()
    raw = re.sub(r"\s*\[\d+\]", "", raw).strip()
    return re.split(r"[：:]\s*", raw, maxsplit=1)[0].strip()


_LEADING_EMOJI = re.compile(
    r"^[\U0001f1e0-\U0001f1ff\U0001f300-\U0001faff\U00002600-\U000027bf\ufe0f\u200d]+\s*"
)


def extract_report_headline(report_html: str) -> str:
    """Extract the first homepage-style headline from a rendered report HTML."""
    match = _HIGHLIGHT_PATTERN.search(report_html)
    if not match:
        return ""
    headline = extract_index_headline(match.group(1))
    return _LEADING_EMOJI.sub("", headline)


def format_report_title_zh(report_date: date, headline: str = "") -> str:
    """Format a report title using the same style as the Chinese homepage."""
    weekday = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][report_date.weekday()]
    title = f"{weekday} {report_date.strftime('%d-%m')}"
    if headline:
        return f"{title} · {headline}"
    return title
