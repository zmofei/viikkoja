from newsbot.generate.selection import (
    SelectionPolicy,
    compute_category_limit,
    count_distinct_stories,
    extract_highlight_ref_groups,
    select_display_articles,
    select_highlight_candidates,
    validate_highlight_refs,
)
from tests.factories import make_report_article


def make_article(
    article_id: int,
    source_name: str,
    score: float,
    category: str,
    url: str,
) -> dict:
    return make_report_article(
        article_id=article_id,
        source_name=source_name,
        score=score,
        category=category,
        url=url,
    )


def test_select_display_articles_balances_source_families():
    articles = [
        make_article(1, "Kauppalehti Asuminen", 9.8, "经济与商业", "https://kl.fi/a/1"),
        make_article(2, "Kauppalehti Asuminen", 9.7, "经济与商业", "https://kl.fi/a/2"),
        make_article(3, "Kauppalehti Tyomarkkinat", 9.6, "政治与政府", "https://kl.fi/a/3"),
        make_article(4, "Kauppalehti Tyomarkkinat", 9.5, "社会与健康", "https://kl.fi/a/4"),
        make_article(5, "Kauppalehti Politiikka", 9.4, "政治与政府", "https://kl.fi/a/5"),
        make_article(6, "Kauppalehti Politiikka", 9.3, "经济与商业", "https://kl.fi/a/6"),
        make_article(7, "YLE Uutiset (FI)", 8.4, "经济与商业", "https://yle.fi/a/7"),
        make_article(8, "YLE Uutiset (FI)", 8.2, "北欧与欧盟", "https://yle.fi/a/8"),
    ]
    policy = SelectionPolicy(
        max_display_items=7,
        max_per_source=2,
        max_per_source_family=4,
        min_items_per_source_family={"YLE": 1},
    )

    selected = select_display_articles(articles, policy)
    names = [article["source_name"] for article in selected]

    assert any(name.startswith("YLE") for name in names)
    assert sum(name.startswith("Kauppalehti") for name in names) == 4
    assert len(selected) == 6


def test_select_highlight_candidates_dedupes_story_and_limits_category():
    articles = [
        make_article(1, "Kauppalehti Asuminen", 9.8, "经济与商业", "https://kl.fi/a/1"),
        make_article(2, "Kauppalehti Tyomarkkinat", 9.7, "经济与商业", "https://kl.fi/a/1"),
        make_article(3, "YLE Uutiset (FI)", 9.0, "经济与商业", "https://yle.fi/a/3"),
        make_article(4, "YLE Uutiset (FI)", 8.9, "经济与商业", "https://yle.fi/a/4"),
        make_article(5, "Kauppalehti Politiikka", 8.8, "政治与政府", "https://kl.fi/a/5"),
    ]
    policy = SelectionPolicy(max_display_items=10, max_highlight_per_category=2)

    candidates = select_highlight_candidates(articles, policy)

    assert [article["id"] for article in candidates] == [1, 3, 5]
    assert count_distinct_stories(candidates) == 3


def test_compute_category_limit_expands_when_few_categories_are_active():
    articles = [
        make_article(1, "YLE News (EN)", 9.8, "政治与政府", "https://yle.fi/a/1"),
        make_article(2, "YLE Uutiset (FI)", 9.7, "政治与政府", "https://yle.fi/a/2"),
        make_article(3, "YLE Talous", 9.6, "经济与商业", "https://yle.fi/a/3"),
        make_article(4, "YLE Talous", 9.5, "社会与健康", "https://yle.fi/a/4"),
    ]

    limit = compute_category_limit(
        articles,
        max_display_items=20,
        base_max_per_category=4,
    )

    assert limit == 7


def test_extract_and_validate_highlight_refs_allows_shared_refs():
    """Merging topics may cause the same ref to appear in multiple highlights."""
    highlights_md = "1. 第一条总结 [1]\n2. 第二条总结 [2][3]\n3. 第三条总结 [1]"

    groups = extract_highlight_ref_groups(highlights_md)

    assert groups == [[1], [2, 3], [1]]
    assert validate_highlight_refs(highlights_md, article_count=4, expected_count=3)


def test_validate_highlight_refs_accepts_unique_refs():
    highlights_md = "1. 第一条总结 [1]\n2. 第二条总结 [2]\n3. 第三条总结 [3][4]"

    assert validate_highlight_refs(highlights_md, article_count=4, expected_count=3)
