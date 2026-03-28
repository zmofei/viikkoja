import json
import logging
import time
from datetime import date, datetime, timezone

from openai import OpenAI

from newsbot.analyze.prompts import (
    SCORING_SYSTEM_PROMPT,
    SCORING_USER_PROMPT,
    format_articles_for_scoring,
)
from newsbot.config import settings
from newsbot.db import Database
from newsbot.glossary import detect_unknown_names, format_glossary_for_text, load_glossary
from newsbot.llm import call_with_retry, get_client
from newsbot.models import AnalyzedArticle, RawArticle, RegionConfig

logger = logging.getLogger(__name__)

BATCH_DELAY = 2  # seconds between consecutive batch calls


async def score_articles(
    db: Database,
    articles: list[RawArticle],
    region: RegionConfig,
) -> list[AnalyzedArticle]:
    """Score articles in batches using OpenAI."""
    client = get_client()
    all_analyzed: list[AnalyzedArticle] = []
    batch_size = settings.scoring_batch_size

    for i in range(0, len(articles), batch_size):
        batch = articles[i : i + batch_size]
        analyzed = await _score_batch(client, db, batch, region)
        all_analyzed.extend(analyzed)
        logger.info("Scored batch %d: %d articles", i // batch_size + 1, len(analyzed))

        # Delay between batches to avoid hitting RPM limits
        if i + batch_size < len(articles):
            time.sleep(BATCH_DELAY)

    return all_analyzed


async def _score_batch(
    client: OpenAI,
    db: Database,
    articles: list[RawArticle],
    region: RegionConfig,
) -> list[AnalyzedArticle]:
    articles_data = [
        {
            "title": a.title,
            "source_name": a.source_name,
            "description": a.description,
            "url": a.url,
        }
        for a in articles
    ]

    glossary = load_glossary(region.slug)
    system_prompt = SCORING_SYSTEM_PROMPT.format(
        scoring_context=region.scoring_context,
        categories=", ".join(region.categories),
    ) + format_glossary_for_text(glossary)
    user_prompt = SCORING_USER_PROMPT.format(
        count=len(articles),
        articles_text=format_articles_for_scoring(articles_data),
    )

    text = call_with_retry(
        client,
        model=settings.scoring_model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
        temperature=0.3,
    )

    results = _parse_scoring_response(text)
    now = datetime.now(timezone.utc)
    analyzed: list[AnalyzedArticle] = []

    for article, result in zip(articles, results):
        if not article.id:
            continue

        item = AnalyzedArticle(
            article_id=article.id,
            score=float(result.get("score", 0)),
            category=result.get("category", region.categories[0]),
            title_zh=result.get("title_zh", article.title),
            summary_zh=result.get("summary_zh", ""),
            title_en=result.get("title_en", article.title),
            summary_en=result.get("summary_en", ""),
            sentiment=result.get("sentiment", "neutral"),
            analyzed_at=now,
        )

        db.insert_analyzed(item)
        db.mark_article_analyzed(article.id)
        analyzed.append(item)

    # Record proper nouns not yet in the glossary for future additions
    all_text = " ".join(f"{a.title_zh} {a.summary_zh}" for a in analyzed)
    unknown = detect_unknown_names(all_text, glossary)
    if unknown:
        logger.info("Unknown proper nouns: %s", ", ".join(unknown))
        db.record_unknown_nouns(region.slug, date.today(), unknown)

    return analyzed


def _parse_scoring_response(text: str) -> list[dict]:
    """Parse JSON array from LLM response, handling markdown code fences."""
    text = text.strip()
    if text.startswith("```"):
        # Strip markdown code fences
        lines = text.split("\n")
        text = "\n".join(lines[1:-1])

    try:
        data = json.loads(text)
        # OpenAI json_object mode wraps arrays in an object
        if isinstance(data, dict):
            # Try common wrapper keys
            for key in ("articles", "results", "scores", "data"):
                if key in data and isinstance(data[key], list):
                    return data[key]
            # If single-key dict with a list value, use it
            vals = list(data.values())
            if len(vals) == 1 and isinstance(vals[0], list):
                return vals[0]
        if isinstance(data, list):
            return data
        return []
    except json.JSONDecodeError:
        logger.warning("Failed to parse scoring response: %s", text[:200])
        return []
