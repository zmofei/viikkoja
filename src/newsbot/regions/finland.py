from newsbot.models import RegionConfig, Source

finland = RegionConfig(
    name="Finland",
    slug="finland",
    timezone="Europe/Helsinki",
    publish_hour=8,
    source_languages=["fi", "en"],
    output_language="zh",
    sources=[
        Source(
            name="YLE News",
            feed_url="https://feeds.yle.fi/uutiset/v1/recent.rss?publisherIds=YLE_NEWS",
            language="en",
            region="finland",
        ),
        Source(
            name="YLE Uutiset",
            feed_url="https://feeds.yle.fi/uutiset/v1/recent.rss?publisherIds=YLE_UUTISET",
            language="fi",
            region="finland",
        ),
        Source(
            name="YLE Talous",
            feed_url="https://feeds.yle.fi/uutiset/v1/recent.rss?publisherIds=YLE_UUTISET&concepts=18-19274",
            language="fi",
            region="finland",
        ),
    ],
    categories=[
        "政治与政府",
        "经济与商业",
        "科技",
        "社会与健康",
        "北欧与欧盟",
        "文化与体育",
    ],
    scoring_context=(
        "You are analyzing Finnish news for Chinese-speaking readers "
        "living in Finland. "
        "Score higher for: immigration/residence permit policy, "
        "housing market, job market, Finland-China relations, "
        "EU policy affecting Finland, major domestic events, "
        "public services changes, education policy, taxes, inflation, "
        "pensions, household finances, layoffs, hiring trends, "
        "wage developments, labor shortages, and housing affordability. "
        "Score lower for: celebrity gossip, minor local incidents, "
        "sports scores, entertainment news, "
        "opinion columns without concrete public impact, "
        "and luxury lifestyle news."
    ),
)
