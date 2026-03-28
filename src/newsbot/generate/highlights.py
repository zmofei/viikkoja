"""LLM-powered highlight generation with validation and fallback."""

import logging
import re

from newsbot.config import settings
from newsbot.generate.prompts import (
    AUDIO_BRIEF_SYSTEM_PROMPT,
    AUDIO_BRIEF_USER_PROMPT,
    HIGHLIGHTS_EN_SYSTEM_PROMPT,
    HIGHLIGHTS_EN_USER_PROMPT,
    HIGHLIGHTS_SYSTEM_PROMPT,
    HIGHLIGHTS_USER_PROMPT,
    format_articles_for_highlights,
    format_articles_for_highlights_en,
)
from newsbot.generate.selection import (
    extract_highlight_ref_groups,
    validate_highlight_refs,
)
from newsbot.glossary import (
    filter_glossary_cities,
    format_glossary_for_audio,
    format_glossary_for_text,
    load_glossary,
)
from newsbot.llm import call_with_retry, get_client

logger = logging.getLogger(__name__)


def build_highlight_length_guidance(count: int) -> str:
    """Describe a concise sentence budget for webpage highlights."""
    count = max(count, 1)
    if count <= 3:
        total_low = count * 3
        total_high = count * 4
        average_label = "around 3-4 sentences"
        sentence_bounds = "2-5"
    elif count <= 6:
        total_low = count * 3
        total_high = count * 4
        average_label = "around 3-4 sentences"
        sentence_bounds = "2-5"
    else:
        total_low = count * 3
        total_high = count * 4
        average_label = "around 3-4 sentences"
        sentence_bounds = "2-5"

    return (
        f"Aim for roughly {total_low}-{total_high} sentences across all {count} highlights. "
        f"Most items should be {average_label}; the top story may run one sentence longer when "
        "needed, while lighter items can stay tighter. "
        f"Keep every highlight within {sentence_bounds} sentences."
    )


def build_audio_brief_length_guidance(count: int) -> str:
    """Describe a richer sentence budget for audio-only briefing seeds."""
    count = max(count, 1)
    if count <= 3:
        total_low = count * 4
        total_high = count * 5
        deep_story_label = "1-2 items should be around 5-6 sentences"
        lighter_story_label = "the remaining items can stay around 3-4 sentences"
        sentence_bounds = "3-6"
    elif count <= 6:
        total_low = 24
        total_high = 30
        deep_story_label = "2-3 items should be around 5-6 sentences"
        lighter_story_label = "the remaining items can stay around 2-3 sentences"
        sentence_bounds = "2-6"
    else:
        total_low = count * 3 + 2
        total_high = count * 4
        deep_story_label = "2-3 items should be around 5-6 sentences"
        lighter_story_label = "the remaining items can stay around 2-3 sentences"
        sentence_bounds = "2-6"

    return (
        f"Aim for roughly {total_low}-{total_high} sentences across all {count} items. "
        f"{deep_story_label}; {lighter_story_label}. "
        "Do not give every item equal depth. "
        f"Keep every item within {sentence_bounds} sentences."
    )


def generate_validated_highlights(
    articles: list[dict], count: int, region_slug: str = "",
) -> str:
    """Generate concise webpage highlights with validation."""
    return _generate_validated_summary(articles, count, _generate_highlights, region_slug)


def generate_validated_audio_brief(
    articles: list[dict], count: int, region_slug: str = "",
) -> str:
    """Generate richer audio briefing items with validation."""
    return _generate_validated_summary(articles, count, _generate_audio_brief, region_slug)


def _generate_validated_summary(
    articles: list[dict],
    count: int,
    generator,
    region_slug: str = "",
    fallback=None,
) -> str:
    """Generate numbered summary items with validation and fallback."""
    if not articles or count <= 0:
        return ""

    attempts = (
        None,
        "CRITICAL: Do not split one article or one story into multiple highlights. "
        "If two articles cover the same or related topic, MERGE them into one highlight "
        "and cite both sources (e.g. [2][3]). Each highlight must cover a distinct topic.",
    )

    for extra_instruction in attempts:
        highlights_md = generator(
            articles, count, extra_instruction=extra_instruction, region_slug=region_slug,
        )
        if validate_highlight_refs(highlights_md, len(articles), count):
            return highlights_md

        refs = extract_highlight_ref_groups(highlights_md)
        logger.warning("Highlight validation failed, retrying with stricter prompt: %s", refs)

    fb = fallback or _fallback_highlights
    return fb(articles, count)


def link_refs(highlights_md: str, articles: list[dict]) -> str:
    """Replace [N] references with markdown links to source URLs."""
    # Strip any markdown links the LLM may have generated (e.g. [1](url))
    # so we don't double-wrap them
    highlights_md = re.sub(r"\[(\d+)\]\([^)]*\)", r"[\1]", highlights_md)
    for i, a in enumerate(articles, 1):
        url = (a.get("url") or "").strip()
        # Use regex to replace bare [N] refs without re-matching inside [[N]]
        if url:
            highlights_md = re.sub(rf"(?<!\[)\[{i}\](?!\()", f"[[{i}]]({url})", highlights_md)
        else:
            highlights_md = re.sub(rf"\s*(?<!\[)\[{i}\](?!\()", "", highlights_md)
    return highlights_md


_CATEGORY_EMOJI = {
    "政治与政府": "🏛️",
    "经济与商业": "💰",
    "科技": "🔬",
    "社会与健康": "🏥",
    "北欧与欧盟": "🌍",
    "文化与体育": "⚽",
}


def _fallback_highlights(articles: list[dict], count: int) -> str:
    lines = []
    fallback_articles = articles[:count]
    for index, article in enumerate(fallback_articles, 1):
        emoji = _CATEGORY_EMOJI.get(article.get("category", ""), "📰")
        summary = re.sub(r"\s+", " ", article["summary_zh"]).strip()
        lines.append(f"{index}. {emoji} **{article['title_zh']}** [{index}]\n{summary}")
    return "\n\n".join(lines)


def _fallback_highlights_en(articles: list[dict], count: int) -> str:
    lines = []
    for index, article in enumerate(articles[:count], 1):
        emoji = _CATEGORY_EMOJI.get(article.get("category", ""), "📰")
        title = article.get("title_en") or article.get("title", "")
        summary = article.get("summary_en") or article.get("summary_zh", "")
        summary = re.sub(r"\s+", " ", summary).strip()
        lines.append(f"{index}. {emoji} **{title}** [{index}]\n{summary}")
    return "\n\n".join(lines)


def _generate_highlights(
    articles: list[dict],
    count: int,
    extra_instruction: str | None = None,
    region_slug: str = "",
) -> str:
    """Call LLM to generate concise webpage highlights from top articles."""
    client = get_client()

    articles_text = format_articles_for_highlights(articles)
    length_guidance = build_highlight_length_guidance(count)

    raw_glossary = load_glossary(region_slug) if region_slug else {}
    glossary = filter_glossary_cities(raw_glossary, articles_text)
    system_prompt = HIGHLIGHTS_SYSTEM_PROMPT.format(
        highlights_count=count,
        length_guidance=length_guidance,
    ) + format_glossary_for_text(glossary)
    contents = HIGHLIGHTS_USER_PROMPT.format(
        articles_text=articles_text,
        highlights_count=count,
        extra_instruction=f"\n\n{extra_instruction}" if extra_instruction else "",
    )

    return call_with_retry(
        client,
        model=settings.scoring_model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": contents},
        ],
        temperature=0.5,
    ).strip()


def generate_validated_highlights_en(
    articles: list[dict], count: int, region_slug: str = "",
) -> str:
    """Generate English webpage highlights with validation."""
    return _generate_validated_summary(
        articles, count, _generate_highlights_en, region_slug,
        fallback=_fallback_highlights_en,
    )


def _generate_highlights_en(
    articles: list[dict],
    count: int,
    extra_instruction: str | None = None,
    region_slug: str = "",
) -> str:
    """Call LLM to generate English highlights from top articles."""
    client = get_client()

    articles_text = format_articles_for_highlights_en(articles)
    length_guidance = build_highlight_length_guidance(count)

    raw_glossary = load_glossary(region_slug) if region_slug else {}
    glossary = filter_glossary_cities(raw_glossary, articles_text)
    system_prompt = HIGHLIGHTS_EN_SYSTEM_PROMPT.format(
        highlights_count=count,
        length_guidance=length_guidance,
    ) + format_glossary_for_text(glossary)
    contents = HIGHLIGHTS_EN_USER_PROMPT.format(
        articles_text=articles_text,
        highlights_count=count,
        extra_instruction=f"\n\n{extra_instruction}" if extra_instruction else "",
    )

    return call_with_retry(
        client,
        model=settings.scoring_model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": contents},
        ],
        temperature=0.5,
    ).strip()


def _generate_audio_brief(
    articles: list[dict],
    count: int,
    extra_instruction: str | None = None,
    region_slug: str = "",
) -> str:
    """Call LLM to generate richer audio briefing items from top articles."""
    client = get_client()

    articles_text = format_articles_for_highlights(articles)
    length_guidance = build_audio_brief_length_guidance(count)

    raw_glossary = load_glossary(region_slug) if region_slug else {}
    glossary = filter_glossary_cities(raw_glossary, articles_text)
    system_prompt = AUDIO_BRIEF_SYSTEM_PROMPT.format(
        highlights_count=count,
        length_guidance=length_guidance,
    ) + format_glossary_for_audio(glossary)
    contents = AUDIO_BRIEF_USER_PROMPT.format(
        articles_text=articles_text,
        highlights_count=count,
        extra_instruction=f"\n\n{extra_instruction}" if extra_instruction else "",
    )

    return call_with_retry(
        client,
        model=settings.scoring_model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": contents},
        ],
        temperature=0.5,
    ).strip()
