import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import groupby

from newsbot.published_dedup import canonicalize_article_url


@dataclass(frozen=True)
class SelectionPolicy:
    max_display_items: int
    max_per_source: int = 2
    max_per_source_family: int = 6
    min_items_per_source_family: dict[str, int] = field(default_factory=dict)
    max_highlights: int = 8
    max_highlight_per_category: int = 2


def source_family(source_name: str) -> str:
    base = source_name.split("(", 1)[0].strip()
    if not base:
        return source_name.strip()
    return base.split()[0]


def article_canonical_url(article: dict) -> str:
    return article.get("canonical_url") or canonicalize_article_url(article.get("url", ""))


def select_display_articles(articles: list[dict], policy: SelectionPolicy) -> list[dict]:
    selected: list[dict] = []
    selected_ids: set[int] = set()
    source_counts: dict[str, int] = defaultdict(int)
    family_counts: dict[str, int] = defaultdict(int)

    ranked = sorted(
        articles, key=lambda a: (-a["score"], a.get("published_at", ""), a.get("id", 0))
    )

    def try_add(article: dict) -> bool:
        article_id = article.get("id")
        if article_id is not None and article_id in selected_ids:
            return False

        src = article["source_name"]
        family = source_family(src)
        if source_counts[src] >= policy.max_per_source:
            return False
        if family_counts[family] >= policy.max_per_source_family:
            return False

        selected.append(article)
        if article_id is not None:
            selected_ids.add(article_id)
        source_counts[src] += 1
        family_counts[family] += 1
        return True

    for family, minimum in policy.min_items_per_source_family.items():
        family_articles = [a for a in ranked if source_family(a["source_name"]) == family]
        for article in family_articles:
            if family_counts[family] >= minimum or len(selected) >= policy.max_display_items:
                break
            try_add(article)

    for article in ranked:
        if len(selected) >= policy.max_display_items:
            break
        try_add(article)

    return sorted(selected, key=lambda a: (-a["score"], a.get("published_at", ""), a.get("id", 0)))


def group_by_category(articles: list[dict], max_per_category: int) -> dict[str, list[dict]]:
    """Group articles by category, sorted by score desc, limited per category."""
    sorted_articles = sorted(articles, key=lambda a: a["category"])
    categories: dict[str, list[dict]] = {}
    for cat, group in groupby(sorted_articles, key=lambda a: a["category"]):
        items = sorted(list(group), key=lambda a: -a["score"])
        categories[cat] = items[:max_per_category]
    return categories


def compute_category_limit(
    articles: list[dict],
    max_display_items: int,
    base_max_per_category: int,
) -> int:
    """Expand the per-category cap when only a few categories are active."""
    active_categories = len({a["category"] for a in articles if a.get("category")})
    if active_categories <= 0:
        return base_max_per_category

    dynamic_limit = math.ceil(max_display_items / active_categories)
    return max(base_max_per_category, min(max_display_items, dynamic_limit))


def dedupe_story_articles(articles: list[dict]) -> list[dict]:
    seen: set[str] = set()
    unique: list[dict] = []

    for article in articles:
        story_id = article_canonical_url(article) or article.get("url", "")
        if not story_id or story_id in seen:
            continue
        seen.add(story_id)
        unique.append(article)

    return unique


def select_highlight_candidates(articles: list[dict], policy: SelectionPolicy) -> list[dict]:
    unique_articles = dedupe_story_articles(articles)
    cat_counts: dict[str, int] = defaultdict(int)
    result: list[dict] = []

    for article in unique_articles:
        category = article["category"]
        if cat_counts[category] >= policy.max_highlight_per_category:
            continue
        result.append(article)
        cat_counts[category] += 1

    return result


def count_distinct_stories(articles: list[dict]) -> int:
    return len(dedupe_story_articles(articles))


def extract_highlight_ref_groups(highlights_md: str) -> list[list[int]]:
    matches = re.findall(
        r"(?:^|\n)(\d+)\.\s+(.*?)(?=(?:\n\d+\.\s+)|\Z)", highlights_md.strip(), re.S
    )
    groups: list[list[int]] = []
    for _, body in matches:
        refs = [int(num) for num in re.findall(r"\[(\d+)\]", body)]
        deduped_refs = list(dict.fromkeys(refs))
        groups.append(deduped_refs)
    return groups


def validate_highlight_refs(highlights_md: str, article_count: int, expected_count: int) -> bool:
    groups = extract_highlight_ref_groups(highlights_md)
    # Merging related articles is fine — accept fewer highlights, reject more
    if not groups or len(groups) > expected_count:
        return False

    for refs in groups:
        if not refs:
            return False
        if any(ref < 1 or ref > article_count for ref in refs):
            return False

    return True
