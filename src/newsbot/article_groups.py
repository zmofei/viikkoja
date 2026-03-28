def build_article_groups(all_articles: list[dict], categories: list[str]) -> list[dict]:
    """Group display articles by category for template rendering."""
    ordered_groups: dict[str, list[dict]] = {category: [] for category in categories}
    overflow_groups: dict[str, list[dict]] = {}

    for display_index, article in enumerate(all_articles, start=1):
        article_with_index = {**article, "display_index": display_index}
        category = article.get("category") or "其他"
        if category in ordered_groups:
            ordered_groups[category].append(article_with_index)
        else:
            overflow_groups.setdefault(category, []).append(article_with_index)

    groups = [
        {"name": category, "articles": items}
        for category, items in ordered_groups.items()
        if items
    ]
    groups.extend(
        {"name": category, "articles": items}
        for category, items in overflow_groups.items()
        if items
    )
    return groups
