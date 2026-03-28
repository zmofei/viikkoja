"""LLM-powered Finnish idiom generation with dedup."""

import json
import logging
import re
import time
from datetime import date

from newsbot.config import settings
from newsbot.generate.prompts import IDIOM_SYSTEM_PROMPT, IDIOM_USER_PROMPT
from newsbot.llm import BASE_DELAY, get_client
from newsbot.published_dedup import normalize_idiom_expression

IDIOM_MAX_RETRIES = 6

logger = logging.getLogger(__name__)


def generate_idiom(
    region_slug: str,
    report_date: date,
    recent_idioms: list[str] | None = None,
) -> dict | None:
    """Call LLM to generate a Finnish idiom of the day."""
    client = get_client()

    blocked = []
    seen = set()
    for expression in recent_idioms or []:
        normalized = normalize_idiom_expression(expression)
        if normalized and normalized not in seen:
            blocked.append(expression)
            seen.add(normalized)

    for attempt in range(IDIOM_MAX_RETRIES):
        try:
            exclude_hint = _build_exclude_hint(blocked)
            contents = IDIOM_USER_PROMPT.format(
                date_seed=report_date.isoformat(),
                exclude_hint=exclude_hint,
            )
            response = client.chat.completions.create(
                model=settings.scoring_model,
                messages=[
                    {"role": "system", "content": IDIOM_SYSTEM_PROMPT},
                    {"role": "user", "content": contents},
                ],
                temperature=0.8,
            )
            text = (response.choices[0].message.content or "").strip()
            # Strip markdown fences if present
            if text.startswith("```"):
                text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            idiom = json.loads(text)
            expression = (idiom.get("expression") or "").strip()
            if not expression:
                logger.warning("Idiom generation returned empty expression")
                if attempt == IDIOM_MAX_RETRIES - 1:
                    return None
                continue

            # Reject idioms where literal and actual meaning are too similar
            literal = (idiom.get("literal_zh") or "").strip()
            meaning = (idiom.get("meaning_zh") or "").strip()
            if literal and meaning and _meanings_too_similar(literal, meaning):
                logger.info(
                    "Idiom literal/meaning too similar (%s ≈ %s), retrying (%d/%d)...",
                    literal, meaning, attempt + 2, IDIOM_MAX_RETRIES,
                )
                if attempt == IDIOM_MAX_RETRIES - 1:
                    return None
                continue

            if expression in blocked or normalize_idiom_expression(expression) in seen:
                logger.info(
                    "Idiom repeated a recently used expression, retrying (%d/%d)...",
                    attempt + 2,
                    IDIOM_MAX_RETRIES,
                )
                if expression not in blocked:
                    blocked.append(expression)
                    seen.add(normalize_idiom_expression(expression))
                if attempt == IDIOM_MAX_RETRIES - 1:
                    return None
                continue

            return idiom
        except json.JSONDecodeError as e:
            logger.warning("Idiom JSON parse error: %s", e)
            if attempt == IDIOM_MAX_RETRIES - 1:
                return None
        except Exception as e:
            err = str(e).lower()
            retryable = {"429", "503", "rate", "unavailable", "overloaded"}
            is_retryable = any(k in err for k in retryable)
            if not is_retryable or attempt == IDIOM_MAX_RETRIES - 1:
                logger.error("Idiom generation failed: %s", e)
                return None
            delay = BASE_DELAY * (2**attempt)
            logger.warning("Rate limited (idiom for %s), retrying in %ds...", region_slug, delay)
            time.sleep(delay)

    return None


def _meanings_too_similar(literal: str, meaning: str) -> bool:
    """Return True if literal and actual meanings are too similar to be idiomatic."""
    def clean(s: str) -> str:
        return re.sub(r"[，。、！？\s]+", "", s)
    a, b = clean(literal), clean(meaning)
    if not a or not b:
        return False
    # Identical after cleanup
    if a == b:
        return True
    # One contains the other entirely
    if a in b or b in a:
        return True
    # Character overlap ratio — if >70% of chars are shared, too similar
    shared = sum(1 for c in a if c in b)
    ratio = shared / max(len(a), len(b))
    return ratio > 0.7


def _build_exclude_hint(blocked: list[str]) -> str:
    if not blocked:
        return ""

    quoted = ", ".join(f'"{expression}"' for expression in blocked[:12])
    return (
        "Do NOT pick any of these recent expressions: "
        f"{quoted}. Choose a completely different expression."
    )
