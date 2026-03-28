import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from newsbot.generate import daily_script as daily_script_module
from newsbot.generate.daily_hosts import get_daily_host_pair
from newsbot.generate.daily_script import (
    DailyDialogueResult,
    _validate_dialogue,
    build_daily_dialogue_prompts,
    build_daily_dialogue_source_text,
    dialogue_to_nlp_texts,
    render_dialogue_text,
    save_daily_dialogue_artifacts,
)
from tests.factories import make_daily_report


def test_build_daily_dialogue_prompts_prefers_categories_json(sample_report):
    system_prompt, user_prompt, host_pair = build_daily_dialogue_prompts(sample_report)

    assert "此刻" in system_prompt
    assert "2026-03-10" in user_prompt
    assert "6 到 7 分钟" in system_prompt
    assert "事实边界" in system_prompt
    assert "自然感来自转场" in system_prompt
    assert "每期要不一样" in system_prompt
    assert "让我们来关注" in system_prompt
    assert "坏：" in system_prompt
    assert "尤其最后两轮，不要用“对，”“嗯，”“好，”“是，”“那，”" in system_prompt
    assert "主持人可以偶尔带出一点和新闻直接相关的生活或工作经验" in system_prompt
    assert "不要为了立人设" in system_prompt
    assert "素材是唯一事实来源" in user_prompt
    assert "**" not in user_prompt
    assert "[1]" not in user_prompt
    assert "标题：" in user_prompt
    assert "Nokia" in user_prompt
    assert host_pair.host_names == ("大伟", "志远")


def test_build_daily_dialogue_source_text_falls_back_to_audio_brief(sample_report):
    report = sample_report.model_copy(update={"categories_json": None})

    source_text = build_daily_dialogue_source_text(report)

    assert "赫尔辛基地铁延伸线" in source_text
    assert "Nokia发布新一代网络设备" in source_text
    assert "**" not in source_text
    assert "[1]" not in source_text


def test_build_daily_dialogue_prompts_adds_optional_recent_context(sample_report):
    recent_report = make_daily_report(
        date=date(2026, 3, 8),
        generated_at=datetime(2026, 3, 8, 12, 0, tzinfo=timezone.utc),
        categories_json=json.dumps(
            {
                "articles": [
                    {
                        "title_zh": "芬兰住房市场继续降温",
                        "summary_zh": "房贷和成交节奏都在放慢。",
                        "category": "经济与商业",
                    }
                ]
            },
            ensure_ascii=False,
        ),
    )

    _, user_prompt, _ = build_daily_dialogue_prompts(
        sample_report,
        recent_reports=[recent_report],
    )

    assert "近7日背景（可选参考）" in user_prompt
    assert "完全可以不用" in user_prompt
    assert "2026-03-08" in user_prompt
    assert "芬兰住房市场继续降温" in user_prompt


def test_build_daily_dialogue_prompts_uses_persisted_evening_pair(sample_report):
    report = sample_report.model_copy(
        update={
            "categories_json": json.dumps(
                {
                    "articles": [
                        {
                            "title_zh": "芬兰政府宣布新预算方案",
                            "summary_zh": "预算重点放在教育和医疗支出。",
                            "category": "政治与政府",
                        }
                    ],
                    "audio_hosts": {"pair_id": "evening", "label": "大一 · 苏苏"},
                },
                ensure_ascii=False,
            )
        }
    )

    system_prompt, user_prompt, host_pair = build_daily_dialogue_prompts(report)

    assert host_pair.pair_id == "evening"
    assert "大一" in system_prompt
    assert "苏苏" in system_prompt
    assert "中文内容编辑和音频制作人，在芬兰生活7年" in system_prompt
    assert "护理与生活服务从业者，在芬兰生活5年" in system_prompt
    assert "第一句固定" in user_prompt
    assert "欢迎来到此刻，我们一起看看今天的世界与生活。" in user_prompt


def test_dialogue_to_nlp_texts_maps_hosts_to_daily_voices():
    host_pair = get_daily_host_pair("evening")
    nlp_texts = dialogue_to_nlp_texts(
        [
            {"host": "大一", "text": "先看第一条新闻。"},
            {"host": "苏苏", "text": "这一条跟通勤影响比较直接。"},
        ],
        host_pair,
    )

    assert nlp_texts == [
        {
            "speaker": "zh_male_dayixiansheng_v2_saturn_bigtts",
            "text": "先看第一条新闻。",
        },
        {
            "speaker": "zh_female_mizaitongxue_v2_saturn_bigtts",
            "text": "这一条跟通勤影响比较直接。",
        },
    ]


def test_render_and_save_daily_dialogue_artifacts(tmp_path):
    host_pair = get_daily_host_pair("morning")
    result = DailyDialogueResult(
        provider="openai",
        model="gpt-4o",
        system_prompt="system prompt",
        user_prompt="user prompt",
        host_pair_id=host_pair.pair_id,
        host_names=host_pair.host_names,
        dialogue=[
            {"host": "大伟", "text": "大家好，欢迎收听芬兰新闻日报。"},
            {"host": "志远", "text": "我们先看今天的几条重点新闻。"},
        ],
        elapsed=1.234,
        input_tokens=111,
        output_tokens=222,
    )

    transcript = render_dialogue_text(result.dialogue)
    assert "[大伟]" in transcript
    assert "[志远]" in transcript

    paths = save_daily_dialogue_artifacts(result, tmp_path / "2026-03-10" / "openai")

    meta = json.loads(paths["meta"].read_text(encoding="utf-8"))
    saved_dialogue = json.loads(paths["json"].read_text(encoding="utf-8"))

    assert paths["text"].exists()
    assert "prompt" not in paths
    assert meta["provider"] == "openai"
    assert meta["host_pair_id"] == "morning"
    assert meta["hosts"] == ["大伟", "志远"]
    assert meta["turn_count"] == 2
    assert saved_dialogue[0]["host"] == "大伟"


def test_validate_dialogue_strips_weak_openers_from_final_two_turns():
    host_pair = get_daily_host_pair("morning")

    cleaned = _validate_dialogue(
        [
            {"host": "大伟", "text": "大家好，我们先看第一条新闻。"},
            {"host": "志远", "text": "对，这条政策和很多家庭都有关。"},
            {"host": "大伟", "text": "嗯，我们明天继续跟进。"},
            {"host": "志远", "text": "对，给自己放松一下。我们明天见。"},
        ],
        host_pair,
    )

    assert cleaned[1]["text"] == "对，这条政策和很多家庭都有关。"
    assert cleaned[2]["text"] == "我们明天继续跟进。"
    assert cleaned[3]["text"] == "给自己放松一下。我们明天见。"


def test_validate_dialogue_keeps_nonfinal_turn_openers():
    host_pair = get_daily_host_pair("morning")

    cleaned = _validate_dialogue(
        [
            {"host": "大伟", "text": "大家好，我们先看第一条新闻。"},
            {"host": "志远", "text": "嗯，这里还有一个细节值得注意。"},
            {"host": "大伟", "text": "最后提醒一句，今晚会降温。"},
            {"host": "志远", "text": "大家注意保暖。我们明天见。"},
        ],
        host_pair,
    )

    assert cleaned[1]["text"] == "嗯，这里还有一个细节值得注意。"


def test_generate_with_anthropic_retries_on_overloaded(monkeypatch):
    attempts = {"count": 0}
    sleeps: list[int] = []
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(529, request=request)

    class FakeMessages:
        def create(self, **kwargs):
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise anthropic.APIStatusError(
                    "Overloaded",
                    response=response,
                    body={"type": "error"},
                )
            return SimpleNamespace(
                usage=SimpleNamespace(input_tokens=11, output_tokens=22),
                content=[SimpleNamespace(text='[{"host":"大一","text":"测试"}]')],
            )

    class FakeClient:
        def __init__(self, api_key):
            self.messages = FakeMessages()

    monkeypatch.setattr(daily_script_module.settings, "anthropic_api_key", "test-key")
    monkeypatch.setattr(daily_script_module.anthropic, "Anthropic", FakeClient)
    monkeypatch.setattr(daily_script_module.time, "sleep", sleeps.append)

    raw, input_tokens, output_tokens, _ = daily_script_module._generate_with_anthropic(
        "claude-opus-4-6",
        "system",
        "user",
    )

    assert attempts["count"] == 3
    assert sleeps == [15, 45]
    assert raw == '[{"host":"大一","text":"测试"}]'
    assert input_tokens == 11
    assert output_tokens == 22


def test_generate_with_anthropic_does_not_retry_on_bad_request(monkeypatch):
    attempts = {"count": 0}
    sleeps: list[int] = []
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(400, request=request)

    class FakeMessages:
        def create(self, **kwargs):
            attempts["count"] += 1
            raise anthropic.BadRequestError(
                "Bad request",
                response=response,
                body={"type": "error"},
            )

    class FakeClient:
        def __init__(self, api_key):
            self.messages = FakeMessages()

    monkeypatch.setattr(daily_script_module.settings, "anthropic_api_key", "test-key")
    monkeypatch.setattr(daily_script_module.anthropic, "Anthropic", FakeClient)
    monkeypatch.setattr(daily_script_module.time, "sleep", sleeps.append)

    with pytest.raises(anthropic.BadRequestError):
        daily_script_module._generate_with_anthropic("claude-opus-4-6", "system", "user")

    assert attempts["count"] == 1
    assert sleeps == []
