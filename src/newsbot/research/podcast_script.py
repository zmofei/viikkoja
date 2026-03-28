"""Long-form dual-host dialogue generation for research episodes.

Adapts the daily_script.py pattern for longer, topic-focused podcasts.
"""

import logging
import re

from newsbot.config import settings
from newsbot.generate.daily_hosts import HostPair, get_daily_host_pair
from newsbot.research.models import Episode
from newsbot.research.prompts import PODCAST_USER, build_podcast_system_prompt

logger = logging.getLogger(__name__)

_AUDIO_FORMULA_TERMS = ("公式", "等于", "乘以", "减去", "加上", "除以", "结果是")
_AUDIO_DECIMAL_RE = re.compile(r"\d+[.,]\d+|[零一二三四五六七八九十百千万两]+块五")
_AUDIO_NUMERIC_EXPR_RE = re.compile(
    r"(百分之[零一二三四五六七八九十百千万两\d]+|"
    r"[零一二三四五六七八九十百千万两\d]+(?:[.,]\d+)?(?:欧元?|块钱?|元|个月|月|年|人|次|天|分|倍|%)|"
    r"\d+(?:[.,]\d+)?)"
)
_INLINE_CITATION_RE = re.compile(r"(?:\[(?:\d+(?:\s*,\s*\d+)*)\])+")


def select_research_host_pair(episode_id: str) -> HostPair:
    """Select host pair for research episodes.

    Default: backup pair (大伟+志远). Small chance of primary pair (苏苏+大一).
    Deterministic based on episode_id.
    """
    import hashlib

    digest = hashlib.sha256(f"research-host:{episode_id}".encode()).digest()
    roll = int.from_bytes(digest[:8], "big") / float(1 << 64)

    if roll < settings.research_primary_host_swap_probability:
        logger.info("Host swap: using primary pair (苏苏+大一) for %s", episode_id)
        return get_daily_host_pair("primary")
    return get_daily_host_pair("backup")


def _format_evidence_highlights(episode: Episode) -> str:
    """Compact evidence for podcast context."""
    ev = episode.evidence
    if not ev:
        return ""

    lines = []
    for c in ev.claims[:15]:  # top claims
        if c.confidence in ("high", "medium"):
            lines.append(f"- {c.text}")

    if ev.direct_quotes:
        lines.append("\nKey quotes:")
        for q in ev.direct_quotes[:5]:
            speaker = f" — {q.speaker}" if q.speaker else ""
            lines.append(f'  "{q.text}"{speaker}')

    return "\n".join(lines)


def lint_audio_number_issues(dialogue: list[dict]) -> list[str]:
    """Flag number-heavy turns that are likely hard to follow in audio."""
    warnings: list[str] = []
    number_counts: list[int] = []

    for index, turn in enumerate(dialogue, start=1):
        text = str(turn.get("text", ""))
        numbers = _extract_audio_numeric_expressions(text)
        number_counts.append(len(numbers))
        snippet = _turn_snippet(text)

        # Short turns cause TTS volume/intonation spikes
        if len(text) < 15:
            warnings.append(
                f"Turn {index}: only {len(text)} chars — TTS may over-dramatize short turns: "
                f"{snippet}"
            )

        formula_terms = [term for term in _AUDIO_FORMULA_TERMS if term in text]
        if formula_terms:
            warnings.append(
                f"Turn {index}: formula-style math ({'、'.join(formula_terms)}) is hard to "
                f"follow in audio: {snippet}"
            )

        if len(numbers) >= 3:
            warnings.append(
                f"Turn {index}: {len(numbers)} numeric expressions in one turn may overload "
                f"listeners: {snippet}"
            )

        if _AUDIO_DECIMAL_RE.search(text):
            warnings.append(
                f"Turn {index}: exact decimal-like amount is hard to follow in audio: {snippet}"
            )

    run_start: int | None = None
    run_total = 0
    for index, count in enumerate(number_counts, start=1):
        if count > 0:
            if run_start is None:
                run_start = index
                run_total = 0
            run_total += count
            continue

        if run_start is not None and index - run_start >= 3 and run_total >= 5:
            warnings.append(
                f"Turns {run_start}-{index - 1}: consecutive number-heavy explanation may be "
                "too dense for podcast listeners"
            )
        run_start = None
        run_total = 0

    if run_start is not None and len(number_counts) + 1 - run_start >= 3 and run_total >= 5:
        warnings.append(
            f"Turns {run_start}-{len(number_counts)}: consecutive number-heavy explanation may "
            "be too dense for podcast listeners"
        )

    return warnings


def detect_unknown_audio_names(dialogue: list[dict], region: str) -> list[str]:
    """Find Latin-script proper nouns left in spoken dialogue after normalization."""
    from newsbot.glossary import detect_unknown_names, load_glossary

    glossary = load_glossary(region)
    all_text = " ".join(str(turn.get("text", "")) for turn in dialogue if isinstance(turn, dict))
    return detect_unknown_names(all_text, glossary)


def strip_inline_citations(text: str) -> str:
    """Remove article-style numeric citations before podcast scripting."""
    text = _INLINE_CITATION_RE.sub("", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r" {2,}", " ", text)
    return text.strip()


def generate_podcast_script(
    episode: Episode,
    intro_note: str = "",
) -> list[dict]:
    """Generate dual-host dialogue JSON from the final article."""
    from anthropic import Anthropic

    from newsbot.glossary import (
        format_glossary_for_audio,
        load_glossary,
    )

    client = Anthropic(api_key=settings.anthropic_api_key)
    host_pair = select_research_host_pair(episode.id)
    host_a, host_b = host_pair.host_names
    brief = episode.brief
    region = settings.default_region

    article_text = strip_inline_citations(episode.final_script_md or "")
    evidence_highlights = _format_evidence_highlights(episode)
    glossary = load_glossary(region)
    glossary_block = format_glossary_for_audio(glossary)

    system_prompt = build_podcast_system_prompt(
        host_pair,
        target_minutes=brief.target_length_minutes if brief else 15,
    ) + glossary_block

    response = client.messages.create(
        model=settings.research_strong_model,
        max_tokens=8192,
        system=system_prompt,
        messages=[{"role": "user", "content": PODCAST_USER.format(
            article_text=article_text,
            evidence_highlights=evidence_highlights,
            intro_note=intro_note,
        )}],
        temperature=0.7,
    )

    raw = response.content[0].text

    from newsbot.research.json_utils import parse_json_response
    dialogue = parse_json_response(raw)

    # Validate required keys
    for turn in dialogue:
        if "speaker" not in turn or "text" not in turn:
            raise ValueError(f"Invalid dialogue turn: {turn}")

    # Structural lint: fix empty turns, speaker mismatches, warn on overlong
    dialogue, struct_warnings = lint_script_structure(dialogue, (host_a, host_b))
    for warning in struct_warnings:
        logger.warning("Script structure: %s", warning)

    logger.info(
        "Podcast script: %d turns (%d %s, %d %s)",
        len(dialogue),
        sum(1 for t in dialogue if t["speaker"] == host_a),
        host_a,
        sum(1 for t in dialogue if t["speaker"] == host_b),
        host_b,
    )

    for warning in lint_audio_number_issues(dialogue):
        logger.warning("Podcast audio review: %s", warning)

    return dialogue


_MAX_TURN_CHARS = 280


def lint_script_structure(
    dialogue: list[dict],
    valid_speakers: tuple[str, str],
) -> tuple[list[dict], list[str]]:
    """Validate and fix structural issues in podcast dialogue.

    Fixes in-place: empty turns removed, speaker names corrected.
    Returns (cleaned_dialogue, warnings).
    """
    warnings: list[str] = []
    host_a, host_b = valid_speakers
    cleaned: list[dict] = []

    for index, turn in enumerate(dialogue, start=1):
        text = str(turn.get("text", "")).strip()

        # Drop empty turns
        if not text:
            warnings.append(f"Turn {index}: empty turn removed")
            continue

        # Fix speaker mismatch
        speaker = turn.get("speaker", "")
        if speaker not in (host_a, host_b):
            fixed_speaker = host_a if len(cleaned) % 2 == 0 else host_b
            warnings.append(
                f"Turn {index}: unknown speaker '{speaker}' → {fixed_speaker}"
            )
            turn = {**turn, "speaker": fixed_speaker}

        # Warn on overlong turns
        if len(text) > _MAX_TURN_CHARS:
            warnings.append(
                f"Turn {index}: {len(text)} chars (max {_MAX_TURN_CHARS})"
            )

        cleaned.append({**turn, "text": text})

    return cleaned, warnings


_MIN_TURN_CHARS = 15


def fix_short_turns(
    dialogue: list[dict],
    speaker_key: str = "speaker",
) -> tuple[list[dict], list[str]]:
    """Merge turns shorter than _MIN_TURN_CHARS into adjacent same-speaker turn.

    Prefers merging into the previous same-speaker turn (append).
    Falls back to the next same-speaker turn (prepend).
    Warns if no same-speaker neighbor exists.
    """
    fixes: list[str] = []
    # Tag short turns for merging
    short = [len(str(t.get("text", ""))) < _MIN_TURN_CHARS for t in dialogue]

    if not any(short):
        return dialogue, fixes

    result: list[dict] = []
    skip: set[int] = set()

    for i, turn in enumerate(dialogue):
        if i in skip:
            continue

        text = str(turn.get("text", "")).strip()
        speaker = turn.get(speaker_key, "")

        if not short[i]:
            result.append(turn)
            continue

        # Try merge into previous same-speaker turn
        merged = False
        for prev_idx in range(len(result) - 1, -1, -1):
            if result[prev_idx].get(speaker_key) == speaker:
                prev_text = result[prev_idx]["text"].rstrip("。，！？、；：")
                result[prev_idx] = {
                    **result[prev_idx],
                    "text": f"{prev_text}，{text}",
                }
                fixes.append(
                    f"Turn {i + 1} ({len(text)} chars) merged into "
                    f"previous {speaker} turn"
                )
                merged = True
                break

        if merged:
            continue

        # Try merge into next same-speaker turn
        for next_idx in range(i + 1, len(dialogue)):
            if next_idx in skip:
                continue
            if dialogue[next_idx].get(speaker_key) == speaker:
                next_text = str(dialogue[next_idx].get("text", "")).strip()
                short_text = text.rstrip("。，！？、；：")
                dialogue[next_idx] = {
                    **dialogue[next_idx],
                    "text": f"{short_text}，{next_text}",
                }
                fixes.append(
                    f"Turn {i + 1} ({len(text)} chars) merged into "
                    f"next {speaker} turn"
                )
                merged = True
                break

        if not merged:
            # No same-speaker neighbor — keep as-is and warn
            fixes.append(
                f"Turn {i + 1} ({len(text)} chars) too short but no "
                f"same-speaker neighbor to merge into"
            )
            result.append(turn)

    return result, fixes


def _extract_audio_numeric_expressions(text: str) -> list[str]:
    return [match.group(0) for match in _AUDIO_NUMERIC_EXPR_RE.finditer(text)]


def _turn_snippet(text: str, limit: int = 28) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."
