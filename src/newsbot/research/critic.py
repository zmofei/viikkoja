"""Rubric-based scoring of drafts."""

import logging

from newsbot.config import settings
from newsbot.research.models import CritiqueScore, Episode
from newsbot.research.prompts import CRITIQUE_SYSTEM, CRITIQUE_USER

logger = logging.getLogger(__name__)


def _format_evidence_for_critique(episode: Episode) -> str:
    """Compact evidence summary for the critic."""
    ev = episode.evidence
    if not ev:
        return "(no evidence)"

    lines = []
    for c in ev.claims:
        lines.append(f"- [{c.confidence}] {c.text}")
    return "\n".join(lines)


def critique_draft(episode: Episode) -> CritiqueScore:
    """Score the latest draft against the rubric."""
    from anthropic import Anthropic

    client = Anthropic(api_key=settings.anthropic_api_key)
    brief = episode.brief

    latest = max(episode.drafts, key=lambda d: d.version)
    evidence_text = _format_evidence_for_critique(episode)

    response = client.messages.create(
        model=settings.research_strong_model,
        max_tokens=2048,
        system=CRITIQUE_SYSTEM,
        messages=[{"role": "user", "content": CRITIQUE_USER.format(
            topic=brief.topic,
            draft_text=latest.content_md,
            evidence_text=evidence_text,
        )}],
        temperature=0.3,
    )

    raw = response.content[0].text

    from newsbot.research.verifier import _parse_json_response
    data = _parse_json_response(raw)
    score = CritiqueScore(**data)

    # Calculate total if not provided
    if score.total == 0:
        dimensions = [
            score.factual_accuracy,
            score.source_quality,
            score.clarity,
            score.narrative_flow,
            score.audience_fit,
            score.spoken_naturalness,
        ]
        score.total = (
            sum(dimensions) / len(dimensions)
            - score.unsupported_claims * 0.5
        )

    logger.info(
        "Critique: total=%.1f (accuracy=%.0f, sources=%.0f, "
        "clarity=%.0f, flow=%.0f, fit=%.0f, natural=%.0f, "
        "unsupported=%d) → %s",
        score.total,
        score.factual_accuracy,
        score.source_quality,
        score.clarity,
        score.narrative_flow,
        score.audience_fit,
        score.spoken_naturalness,
        score.unsupported_claims,
        score.redirect_to or "pass",
    )

    return score
