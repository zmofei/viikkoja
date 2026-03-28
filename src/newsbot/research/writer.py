"""Outline + draft + revision from frozen evidence."""

import json
import logging
import re

from newsbot.config import settings
from newsbot.glossary import load_glossary
from newsbot.llm import call_with_retry, get_client
from newsbot.research.models import (
    CritiqueScore,
    Draft,
    Episode,
    Outline,
)
from newsbot.research.prompts import (
    DRAFT_SYSTEM,
    DRAFT_USER,
    OUTLINE_SYSTEM,
    OUTLINE_USER,
    REVISE_SYSTEM,
    REVISE_USER,
)

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"^```\w*\n(.*?)```\s*$", re.DOTALL)


def _strip_fences(text: str) -> str:
    """Remove wrapping code fences if the model added them."""
    m = _FENCE_RE.match(text.strip())
    return m.group(1).strip() if m else text


def _format_evidence(episode: Episode) -> str:
    """Format evidence pack for writer prompts."""
    ev = episode.evidence
    if not ev:
        return "(no evidence)"

    lines = []
    for c in ev.claims:
        conf = f"[{c.confidence}]"
        src = ", ".join(c.supporting_sources[:3])
        lines.append(f"- {conf} {c.text} (sources: {src})")

    if ev.direct_quotes:
        lines.append("\nDirect quotes:")
        for q in ev.direct_quotes:
            speaker = f" — {q.speaker}" if q.speaker else ""
            lines.append(f'  "{q.text}"{speaker} ({q.source})')

    return "\n".join(lines)


def _format_sources_list(episode: Episode) -> str:
    """Numbered list of sources for [N] references."""
    lines = []
    for i, s in enumerate(episode.sources, 1):
        lines.append(f"[{i}] {s.url} — {s.title}")
    return "\n".join(lines)


def _format_city_glossary(episode: Episode, *texts: str) -> str:
    """Relevant city-name mappings for article-style first mentions."""
    glossary = load_glossary(episode.region)
    cities = glossary.get("cities", {})
    if not cities:
        return "(none)"

    haystack = "\n".join(part for part in texts if part)
    lines = []
    for name, info in cities.items():
        zh = info.get("zh", "").strip()
        tag = info.get("tag", "").strip()
        article_name = f"{zh}{tag}" if zh else ""
        if not article_name:
            continue
        if article_name in haystack or name in haystack:
            lines.append(f"- {article_name}（{name}）")

    if not lines:
        return "(none)"
    return "\n".join(lines)


# ── Outline

def generate_outline(episode: Episode) -> Outline:
    """Generate article outline from frozen evidence."""
    from anthropic import Anthropic

    client = Anthropic(api_key=settings.anthropic_api_key)
    brief = episode.brief
    evidence_text = _format_evidence(episode)

    response = client.messages.create(
        model=settings.research_strong_model,
        max_tokens=4096,
        system=OUTLINE_SYSTEM,
        messages=[{"role": "user", "content": OUTLINE_USER.format(
            topic=brief.topic,
            audience=brief.audience,
            tone=brief.tone,
            must_cover=", ".join(brief.must_cover) or "(none)",
            must_avoid=", ".join(brief.must_avoid) or "(none)",
            claim_count=len(episode.evidence.claims),
            quote_count=len(episode.evidence.direct_quotes),
            evidence_text=evidence_text,
        )}],
        temperature=0.5,
    )

    raw = response.content[0].text
    from newsbot.research.verifier import _parse_json_response
    data = _parse_json_response(raw)
    outline = Outline(**data)

    logger.info(
        "Outline: %d sections, hook: %s...",
        len(outline.sections),
        outline.hook[:50],
    )
    return outline


# ── Draft

def generate_draft(episode: Episode) -> Draft:
    """Write a full article draft from outline + evidence."""
    client = get_client()
    brief = episode.brief
    evidence_text = _format_evidence(episode)
    sources_list = _format_sources_list(episode)
    city_glossary = _format_city_glossary(
        episode,
        brief.topic if brief else "",
        evidence_text,
    )

    outline_text = ""
    if episode.outline:
        outline_text = json.dumps(
            episode.outline.model_dump(),
            ensure_ascii=False,
            indent=2,
        )

    raw = call_with_retry(
        client,
        model=settings.research_cheap_model,
        messages=[
            {"role": "system", "content": DRAFT_SYSTEM.format(
                tone=brief.tone,
            )},
            {"role": "user", "content": DRAFT_USER.format(
                topic=brief.topic,
                outline_text=outline_text,
                evidence_text=evidence_text,
                city_glossary=city_glossary,
                sources_list=sources_list,
            )},
        ],
        temperature=0.6,
    )

    raw = _strip_fences(raw)
    version = len(episode.drafts) + 1
    draft = Draft(version=version, content_md=raw)

    logger.info("Draft v%d: %d characters", version, len(raw))
    return draft


# ── Revision

def revise_draft(episode: Episode, critique: CritiqueScore) -> Draft:
    """Revise the latest draft based on critique feedback."""
    client = get_client()
    evidence_text = _format_evidence(episode)
    sources_list = _format_sources_list(episode)

    latest = max(episode.drafts, key=lambda d: d.version)
    city_glossary = _format_city_glossary(
        episode,
        episode.brief.topic if episode.brief else "",
        evidence_text,
        latest.content_md,
    )

    raw = call_with_retry(
        client,
        model=settings.research_cheap_model,
        messages=[
            {"role": "system", "content": REVISE_SYSTEM},
            {"role": "user", "content": REVISE_USER.format(
                critique_text=json.dumps(
                    critique.model_dump(),
                    ensure_ascii=False,
                    indent=2,
                    default=str,
                ),
                revision_instructions=critique.revision_instructions,
                draft_text=latest.content_md,
                evidence_text=evidence_text,
                city_glossary=city_glossary,
                sources_list=sources_list,
            )},
        ],
        temperature=0.5,
    )

    raw = _strip_fences(raw)
    version = len(episode.drafts) + 1
    draft = Draft(version=version, content_md=raw)

    logger.info("Revised draft v%d: %d characters", version, len(raw))
    return draft
