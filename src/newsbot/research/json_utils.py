"""Robust JSON parsing for LLM responses.

Tries deterministic fixes first (fence stripping, object/array extraction,
trailing comma removal) before falling back to a cheap LLM repair call.
"""

import json
import logging
import re

logger = logging.getLogger(__name__)


def parse_json_response(raw: str) -> dict | list:
    """Parse JSON from LLM response, handling fences and minor errors."""
    raw = raw.strip()

    # Strip markdown fences
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1]
        raw = raw.rsplit("```", 1)[0].strip()

    # Try direct parse first
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # Try extracting the first JSON array
    match = re.search(r"\[.*\]", raw, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    # Try extracting the first JSON object
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    # Fix trailing commas
    cleaned = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    # Last resort: ask a cheap model to fix the JSON
    logger.warning("JSON parse failed, attempting LLM repair...")
    try:
        return _llm_repair_json(raw)
    except Exception:
        logger.error(
            "All JSON parse attempts failed. Raw response:\n%s",
            raw[:1000],
        )
        raise


def _llm_repair_json(broken: str) -> dict | list:
    """Use a cheap model to fix malformed JSON."""
    from newsbot.llm import call_with_retry, get_client

    client = get_client()
    fixed = call_with_retry(
        client,
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": (
                "Fix the following broken JSON. Return ONLY valid JSON, "
                "nothing else. Do not change the content, only fix "
                "syntax errors (unescaped quotes, trailing commas, etc)."
            )},
            {"role": "user", "content": broken},
        ],
        temperature=0,
        response_format={"type": "json_object"},
    )
    return json.loads(fixed)
