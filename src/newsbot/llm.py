"""Shared OpenAI client and retry logic."""

import logging
import time

from openai import OpenAI

from newsbot.config import settings

logger = logging.getLogger(__name__)

# ── Retry config
MAX_RETRIES = 3
BASE_DELAY = 5  # seconds (5s → 10s → 20s)

_RETRYABLE_KEYWORDS = {"429", "503", "rate", "unavailable", "overloaded"}


def get_client() -> OpenAI:
    """Return an OpenAI client configured from settings."""
    return OpenAI(api_key=settings.openai_api_key)


def call_with_retry(client: OpenAI, **kwargs) -> str:
    """Call OpenAI chat completions with exponential backoff on transient errors."""
    for attempt in range(MAX_RETRIES):
        try:
            response = client.chat.completions.create(**kwargs)
            return response.choices[0].message.content or ""
        except Exception as e:
            err = str(e).lower()
            is_retryable = any(k in err for k in _RETRYABLE_KEYWORDS)
            if not is_retryable or attempt == MAX_RETRIES - 1:
                raise
            delay = BASE_DELAY * (2**attempt)
            logger.warning(
                "Rate limited, retrying in %ds (attempt %d/%d)...",
                delay,
                attempt + 2,
                MAX_RETRIES,
            )
            time.sleep(delay)
    return ""
