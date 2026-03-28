from newsbot.models import RegionConfig, Source

finland_evening = RegionConfig(
    name="Finland Evening",
    slug="finland-evening",
    timezone="Europe/Helsinki",
    publish_hour=19,
    source_languages=["fi"],
    output_language="zh",
    sources=[
        Source(
            name="Ilta-Sanomat",
            feed_url="https://www.is.fi/rss/tuoreimmat.xml",
            language="fi",
            region="finland-evening",
        ),
    ],
    categories=[
        "政治与政府",
        "经济与商业",
        "科技",
        "社会与健康",
        "北欧与欧盟",
        "文化与体育",
        "生活百态",
    ],
    scoring_context=(
        "You are analyzing Finnish tabloid news for Chinese-speaking readers "
        "living in Finland. "
        "Score higher for: daily life in Finland, consumer prices, "
        "human interest stories, immigration/residence, housing, "
        "job market, public safety, weather and seasonal events, "
        "viral or amusing Finnish stories, cultural differences, "
        "Finland-China relations, EU policy affecting daily life, "
        "public services changes, health and parenting topics. "
        "Score lower for: celebrity gossip about non-Finnish people, "
        "minor sports scores, pure entertainment and TV reviews, "
        "opinion columns without concrete public impact."
    ),
)
