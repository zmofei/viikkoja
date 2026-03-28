import pytest

from newsbot.analyze import scorer as scorer_module
from tests.factories import (
    make_analyzed_article,
    make_raw_article,
    make_region_config,
)
from tests.fakes import RecordingAnalysisDB
from tests.fixture_loader import read_fixture_text


def test_parse_scoring_response_handles_code_fences_and_wrapped_results():
    raw = f"```json\n{read_fixture_text('llm', 'scoring_results.json')}\n```"

    results = scorer_module._parse_scoring_response(raw)

    assert [item["title_zh"] for item in results] == [
        "芬兰政府公布预算方案",
        "Nokia推出新网络设备",
    ]


def test_parse_scoring_response_returns_empty_list_for_invalid_json():
    assert scorer_module._parse_scoring_response("{not valid json") == []


@pytest.mark.anyio
async def test_score_batch_inserts_analyzed_articles_from_fixture_response(monkeypatch):
    db = RecordingAnalysisDB()
    region = make_region_config(categories=["政治与政府", "科技"])
    articles = [
        make_raw_article(id=11, title="Budget", description="Budget desc", url="https://example.com/1"),
        make_raw_article(
            id=12,
            title="Nokia",
            description="Nokia desc",
            url="https://example.com/2",
            guid="yle-2",
        ),
    ]

    monkeypatch.setattr(
        scorer_module,
        "call_with_retry",
        lambda client, **kwargs: read_fixture_text("llm", "scoring_results.json"),
    )

    analyzed = await scorer_module._score_batch(object(), db, articles, region)

    assert len(analyzed) == 2
    assert [item.article_id for item in analyzed] == [11, 12]
    assert [item.score for item in analyzed] == [8.7, 7.4]
    assert [item.category for item in analyzed] == ["政治与政府", "科技"]
    assert [item.title_zh for item in db.inserted] == [
        "芬兰政府公布预算方案",
        "Nokia推出新网络设备",
    ]
    assert db.marked_article_ids == [11, 12]


@pytest.mark.anyio
async def test_score_articles_batches_requests_and_sleeps_between_batches(monkeypatch):
    articles = [
        make_raw_article(id=1, guid="a-1"),
        make_raw_article(id=2, guid="a-2"),
        make_raw_article(id=3, guid="a-3"),
    ]
    region = make_region_config()
    sleep_calls: list[int] = []
    batches: list[list[int]] = []

    async def fake_score_batch(client, db, batch, batch_region):
        assert client is client_sentinel
        assert batch_region is region
        batches.append([article.id for article in batch])
        return [
            make_analyzed_article(
                article_id=article.id,
                id=article.id,
                title_zh=f"标题 {article.id}",
                score=8.0 + article.id / 10,
            )
            for article in batch
        ]

    client_sentinel = object()
    monkeypatch.setattr(scorer_module.settings, "scoring_batch_size", 2)
    monkeypatch.setattr(scorer_module, "get_client", lambda: client_sentinel)
    monkeypatch.setattr(scorer_module, "_score_batch", fake_score_batch)
    monkeypatch.setattr(scorer_module.time, "sleep", lambda seconds: sleep_calls.append(seconds))

    analyzed = await scorer_module.score_articles(object(), articles, region)

    assert [item.article_id for item in analyzed] == [1, 2, 3]
    assert batches == [[1, 2], [3]]
    assert sleep_calls == [scorer_module.BATCH_DELAY]
