"""Claim extraction, confidence labeling, evidence pack assembly."""

import logging
from datetime import datetime

from newsbot.config import settings
from newsbot.research.json_utils import parse_json_response
from newsbot.research.models import (
    Claim,
    DirectQuote,
    Episode,
    EvidencePack,
)
from newsbot.research.prompts import VERIFY_SYSTEM, VERIFY_USER

logger = logging.getLogger(__name__)

# Backward compat alias for existing callers
_parse_json_response = parse_json_response


def _format_sources(episode: Episode) -> str:
    """Format sources for the verifier prompt.

    Uses full content_text when available so the verifier can extract
    claims from complete source material, not just the LLM summary.
    """
    lines = []
    for s in episode.sources:
        # Prefer full content, fall back to summary
        body = s.content_text or s.summary_zh or "(no content)"
        lines.append(
            f"=== [{s.source_class}] {s.url} ===\n"
            f"Title: {s.title}\n"
            f"Content:\n{body}"
        )
    return "\n\n".join(lines) or "(no sources)"


def _format_interviews(episode: Episode) -> str:
    """Format interview materials for the verifier prompt."""
    lines = []
    for iv in episode.interviews:
        lines.append(
            f"- [{iv.type}] Speaker: {iv.speaker} (ID: {iv.id})\n"
            f"  {iv.content[:500]}..."
            if len(iv.content) > 500 else
            f"- [{iv.type}] Speaker: {iv.speaker} (ID: {iv.id})\n"
            f"  {iv.content}"
        )
    return "\n".join(lines) or "(no interviews)"


def build_evidence_pack(
    episode: Episode,
    force: bool = False,
) -> EvidencePack:
    """Extract claims from sources + interviews, label confidence."""
    from newsbot.research.episode import _episode_dir

    raw_path = _episode_dir(episode.id) / "verify_raw.json"
    brief = episode.brief

    # Reuse cached raw response unless --force
    if raw_path.exists() and not force:
        logger.info("Reusing cached verify response from %s", raw_path)
        raw = raw_path.read_text()
    else:
        from anthropic import Anthropic

        client = Anthropic(api_key=settings.anthropic_api_key)

        sources_text = _format_sources(episode)
        interviews_text = _format_interviews(episode)

        prompt_user = VERIFY_USER.format(
            topic=brief.topic,
            audience=brief.audience,
            source_count=len(episode.sources),
            sources_text=sources_text,
            interview_count=len(episode.interviews),
            interviews_text=interviews_text,
        )

        response = client.messages.create(
            model=settings.research_strong_model,
            max_tokens=8192,
            system=VERIFY_SYSTEM,
            messages=[{"role": "user", "content": prompt_user}],
            temperature=0.3,
        )

        raw = response.content[0].text
        raw_path.write_text(raw)
        logger.info("Saved raw verify response to %s", raw_path)

    data = _parse_json_response(raw)

    claims = [Claim(**c) for c in data.get("claims", [])]
    quotes = [DirectQuote(**q) for q in data.get("direct_quotes", [])]
    open_questions = data.get("open_questions", [])

    evidence = EvidencePack(
        topic=brief.topic,
        audience=brief.audience,
        claims=claims,
        direct_quotes=quotes,
        open_questions=open_questions,
        frozen=True,
        frozen_at=datetime.now(),
    )

    logger.info(
        "Evidence pack: %d claims (%d high, %d medium, %d low), "
        "%d quotes, %d open questions",
        len(claims),
        sum(1 for c in claims if c.confidence == "high"),
        sum(1 for c in claims if c.confidence == "medium"),
        sum(1 for c in claims if c.confidence == "low"),
        len(quotes),
        len(open_questions),
    )

    return evidence
