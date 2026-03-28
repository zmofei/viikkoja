import json
from datetime import date, datetime, timezone

from newsbot.generate.daily_hosts import get_daily_host_pair
from newsbot.generate.daily_script import DailyDialogueResult
from newsbot.models import AnalyzedArticle, DailyReport, RawArticle, RegionConfig, Source


def make_source(**overrides) -> Source:
    data = {
        "name": "YLE",
        "feed_url": "https://example.com/rss",
        "language": "fi",
        "region": "finland",
    }
    data.update(overrides)
    return Source(**data)


def make_region_config(**overrides) -> RegionConfig:
    data = {
        "name": "Finland",
        "slug": "finland",
        "timezone": "Europe/Helsinki",
        "publish_hour": 8,
        "source_languages": ["fi"],
        "output_language": "zh",
        "sources": [make_source()],
        "categories": ["政治与政府", "经济与商业", "科技"],
        "scoring_context": "",
    }
    data.update(overrides)
    return RegionConfig(**data)


def make_raw_article(**overrides) -> RawArticle:
    data = {
        "id": 1,
        "source_name": "YLE",
        "region": "finland",
        "title": "Hallitus julkaisi uuden budjetin",
        "url": "https://yle.fi/a/74-20000001",
        "description": "Budjettiesitys etenee eduskuntaan.",
        "published_at": datetime(2026, 3, 10, 9, 0, tzinfo=timezone.utc),
        "fetched_at": datetime(2026, 3, 10, 10, 0, tzinfo=timezone.utc),
        "guid": "yle-1",
        "content": "Ensimmäinen kappale.\n\nToinen kappale.",
        "status": "pending",
    }
    data.update(overrides)
    return RawArticle(**data)


def make_analyzed_article(**overrides) -> AnalyzedArticle:
    data = {
        "id": 1,
        "article_id": 1,
        "score": 8.5,
        "category": "政治与政府",
        "title_zh": "芬兰政府宣布新预算方案",
        "summary_zh": "预算重点放在教育和医疗支出。",
        "sentiment": "neutral",
        "analyzed_at": datetime(2026, 3, 10, 11, 0, tzinfo=timezone.utc),
    }
    data.update(overrides)
    return AnalyzedArticle(**data)


def make_report_article(article_id: int = 1, **overrides) -> dict:
    data = {
        "id": article_id,
        "source_name": f"Source {((article_id - 1) // 2) + 1}",
        "title": f"Original {article_id}",
        "title_zh": f"标题 {article_id}",
        "summary_zh": f"摘要 {article_id}",
        "url": f"https://example.com/{article_id}",
        "guid": f"guid-{article_id}",
        "score": 8.0,
        "category": "经济与商业",
        "sentiment": "neutral",
        "description": None,
        "content": None,
        "published_at": f"2026-03-14T{article_id:02d}:00:00+00:00",
        "fetched_at": "2026-03-14T12:00:00+00:00",
    }
    data.update(overrides)
    return data


def make_daily_report(**overrides) -> DailyReport:
    edition = overrides.get("edition", "morning")
    host_pair = get_daily_host_pair("morning" if edition == "morning" else "evening")
    data = {
        "region": "finland",
        "date": date(2026, 3, 10),
        "edition": edition,
        "highlights_md": (
            "1. **芬兰政府宣布新预算方案**，涉及教育和医疗领域。\n"
            "2. **赫尔辛基地铁延伸线**开通测试运行。\n"
            "3. **Nokia发布新一代网络设备**，5G技术突破。"
        ),
        "audio_brief_md": (
            "1. **芬兰政府宣布新预算方案**，涉及教育和医疗领域。"
            "这份预算调整不只是数字变化，也会影响家庭对公共服务的预期。"
            "对在芬华人来说，教育和医疗支出的变化尤其值得持续关注。[1]\n"
            "2. **赫尔辛基地铁延伸线**开通测试运行。"
            "这意味着城市通勤网络可能进一步扩展，居民的出行半径会随之变化。"
            "如果后续正式投入运营，相关区域的生活便利度和房屋吸引力也可能上升。[2]\n"
            "3. **Nokia发布新一代网络设备**，5G技术突破。"
            "这不仅关系到企业本身的市场表现，也关系到芬兰科技产业的国际竞争力。"
            "对关注就业和产业趋势的在芬华人来说，这是值得跟进的信号。[3]"
        ),
        "full_report_md": "# 芬兰日报 2026-03-10\n\n测试报告内容。",
        "full_report_html": "<h1>芬兰日报 2026-03-10</h1><p>测试报告内容。</p>",
        "audio_path": "data/output/reports/2026-03-10.mp3",
        "audio_duration": "4:32",
        "audio_size": 543210,
        "idiom_json": None,
        "categories_json": json.dumps(
            {
                "articles": [
                    {
                        "title_zh": "芬兰政府宣布新预算方案",
                        "url": "https://example.com/budget",
                        "score": 8.2,
                        "category": "政治与政府",
                    },
                    {
                        "title_zh": "Nokia发布新一代网络设备",
                        "url": "https://example.com/nokia",
                        "score": 7.9,
                        "category": "科技",
                    },
                ],
                "all_articles": [
                    {
                        "title_zh": "芬兰政府宣布新预算方案",
                        "url": "https://example.com/budget",
                        "source_name": "YLE",
                        "category": "政治与政府",
                    },
                    {
                        "title_zh": "Nokia发布新一代网络设备",
                        "url": "https://example.com/nokia",
                        "source_name": "YLE",
                        "category": "科技",
                    },
                ],
                "audio_hosts": {"pair_id": host_pair.pair_id, "label": host_pair.display_label},
            },
            ensure_ascii=False,
        ),
        "article_count": 8,
        "generated_at": datetime(2026, 3, 10, 12, 0, 0, tzinfo=timezone.utc),
    }
    data.update(overrides)
    return DailyReport(**data)


def make_daily_dialogue_result(**overrides) -> DailyDialogueResult:
    host_pair = get_daily_host_pair(str(overrides.get("host_pair_id", "morning")))
    data = {
        "provider": "openai",
        "model": "gpt-4o",
        "system_prompt": "system prompt",
        "user_prompt": "user prompt",
        "host_pair_id": host_pair.pair_id,
        "host_names": host_pair.host_names,
        "dialogue": [
            {"host": "大伟", "text": "大家好，我们先看今天最重要的一条新闻。"},
            {"host": "志远", "text": "这条新闻和赫尔辛基的日常生活关系很近。"},
        ],
        "elapsed": 1.2,
        "input_tokens": 120,
        "output_tokens": 240,
    }
    data.update(overrides)
    return DailyDialogueResult(**data)
