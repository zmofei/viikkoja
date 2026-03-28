from datetime import date, datetime

import pytest

from newsbot.distribute import wechat as wechat_module
from newsbot.distribute.wechat import _build_wechat_metadata
from tests.factories import make_daily_report
from tests.fakes import FakeResponse


def make_report(highlights_md: str, article_count: int = 6):
    return make_daily_report(
        date=date(2026, 3, 17),
        highlights_md=highlights_md,
        audio_brief_md=None,
        full_report_md="",
        full_report_html="",
        audio_path=None,
        audio_duration=None,
        audio_size=None,
        idiom_json=None,
        categories_json=None,
        article_count=article_count,
        generated_at=datetime(2026, 3, 17, 17, 0, 0),
    )


def test_build_wechat_metadata_strips_emoji_from_title_and_digest():
    report = make_report("1. 🏛️ **政府预算谈判继续** [1](https://example.com/article)")

    title, digest = _build_wechat_metadata(report)

    assert title == "政府预算谈判继续 | 此刻 17.03"
    assert digest == "政府预算谈判继续"


def test_build_wechat_metadata_falls_back_when_highlight_has_only_emoji():
    report = make_report("1. 🏛️ [1](https://example.com/article)", article_count=8)

    title, digest = _build_wechat_metadata(report)

    assert title == "此刻 17.03 · 8条芬兰新闻"
    assert digest == title


def test_render_content_uses_plain_paragraphs_for_all_articles(monkeypatch, sample_report):
    monkeypatch.setattr(wechat_module.settings, "base_url", "https://viikkoja.fi")

    html = wechat_module._render_content(sample_report)

    assert "<ol" not in html
    assert "<li" not in html
    assert 'style="color: #999; margin-right: 6px;">1.</span>' not in html
    assert 'style="color: #999; margin-right: 6px;">2.</span>' not in html
    assert "政治与政府" in html
    assert "科技" in html
    assert "1 条" in html
    assert "芬兰政府宣布新预算方案" in html
    assert "Nokia发布新一代网络设备" in html
    assert "完整音频播客请点文末" in html
    assert "此刻 VIIKKOJA.FI" in html
    assert "点文末「阅读原文」收听完整音频" in html
    assert 'href="https://viikkoja.fi/reports/2026-03-10.mp3"' not in html
    assert 'href="https://example.com/budget"' not in html
    assert 'href="https://example.com/nokia"' not in html


def test_get_access_token_prefers_prefetched_env(monkeypatch):
    monkeypatch.setenv("NEWSBOT_WECHAT_TOKEN", "prefetched-token")

    def fail_http_get(*args, **kwargs):
        raise AssertionError("httpx.get should not be called when env token is set")

    monkeypatch.setattr(wechat_module.httpx, "get", fail_http_get)

    token = wechat_module._get_access_token()

    assert token == "prefetched-token"


def test_get_access_token_fetches_remote_token(monkeypatch):
    captured: dict[str, object] = {}

    def fake_get(url, params, timeout):
        captured["url"] = url
        captured["params"] = params
        captured["timeout"] = timeout
        return FakeResponse(json_data={"access_token": "token-123"})

    monkeypatch.delenv("NEWSBOT_WECHAT_TOKEN", raising=False)
    monkeypatch.setattr(wechat_module.settings, "wechat_appid", "appid-1")
    monkeypatch.setattr(wechat_module.settings, "wechat_appsecret", "secret-1")
    monkeypatch.setattr(wechat_module.httpx, "get", fake_get)

    token = wechat_module._get_access_token()

    assert token == "token-123"
    assert captured["url"].endswith("/token")
    assert captured["params"]["appid"] == "appid-1"
    assert captured["params"]["secret"] == "secret-1"


def test_create_draft_posts_expected_payload(monkeypatch):
    captured: dict[str, object] = {}

    def fake_post(url, params, json, timeout):
        captured["url"] = url
        captured["params"] = params
        captured["json"] = json
        captured["timeout"] = timeout
        return FakeResponse(json_data={"media_id": "draft-1"})

    monkeypatch.setattr(wechat_module.httpx, "post", fake_post)

    media_id = wechat_module._create_draft(
        "token-1",
        "标题",
        "<p>正文</p>",
        "thumb-1",
        "摘要",
        "https://viikkoja.fi/reports/2026-03-10.html",
    )

    assert media_id == "draft-1"
    assert captured["url"].endswith("/draft/add")
    assert captured["params"] == {"access_token": "token-1"}
    article = captured["json"]["articles"][0]
    assert article["title"] == "标题"
    assert article["digest"] == "摘要"
    assert article["thumb_media_id"] == "thumb-1"
    assert article["content_source_url"] == "https://viikkoja.fi/reports/2026-03-10.html"


def test_freepublish_raises_on_errcode(monkeypatch):
    monkeypatch.setattr(
        wechat_module.httpx,
        "post",
        lambda *args, **kwargs: FakeResponse(
            json_data={"errcode": 48001, "errmsg": "forbidden"}
        ),
    )

    with pytest.raises(RuntimeError, match="freepublish error"):
        wechat_module._freepublish("token-1", "draft-1")


def test_publish_wechat_returns_true_when_freepublish_is_unavailable(
    monkeypatch,
    sample_report,
    caplog,
):
    monkeypatch.setattr(wechat_module.settings, "wechat_appid", "appid-1")
    monkeypatch.setattr(wechat_module.settings, "wechat_appsecret", "secret-1")
    monkeypatch.setattr(wechat_module.settings, "base_url", "https://viikkoja.fi")
    monkeypatch.setattr(wechat_module, "_get_access_token", lambda: "token-1")
    monkeypatch.setattr(
        wechat_module,
        "_extract_hero_url",
        lambda report: "https://img.example.com/hero.jpg",
    )
    monkeypatch.setattr(wechat_module, "_upload_cover_image", lambda token, url: "thumb-1")
    monkeypatch.setattr(wechat_module, "_render_content", lambda report: "<p>正文</p>")
    monkeypatch.setattr(wechat_module, "_build_wechat_metadata", lambda report: ("标题", "摘要"))
    monkeypatch.setattr(wechat_module, "_create_draft", lambda *args: "draft-1")
    monkeypatch.setattr(
        wechat_module,
        "_freepublish",
        lambda token, draft_id: (_ for _ in ()).throw(RuntimeError("api unauthorized")),
    )

    with caplog.at_level("INFO"):
        published = wechat_module.publish_wechat(sample_report)

    assert published is True
    assert "Draft ready" in caplog.text
