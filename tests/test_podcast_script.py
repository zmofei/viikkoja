"""Tests for research podcast script linting."""

from newsbot.generate.daily_hosts import get_daily_host_pair
from newsbot.research.pipeline import _warn_and_record_unknown_audio_names
from newsbot.research.podcast_script import (
    detect_unknown_audio_names,
    lint_audio_number_issues,
    lint_script_structure,
    strip_inline_citations,
)
from newsbot.research.prompts import build_podcast_system_prompt


def test_lint_audio_number_issues_flags_formulaic_math_sequence():
    dialogue = [
        {
            "speaker": "志远",
            "text": (
                "公式是这样的：住房补贴等于百分之七十，乘以可认定住房支出减去"
                "基本自付额。"
            ),
        },
        {
            "speaker": "大伟",
            "text": (
                "我用官方的例子来说明。一个人独居，月租七百欧，收入是失业金"
                "每月八百欧。"
            ),
        },
        {
            "speaker": "志远",
            "text": (
                "单人的住房支出上限是四百四十七欧，虽然实际租金七百，但只能按"
                "四百四十七算。他的基本自付额是十九块五。"
            ),
        },
        {
            "speaker": "大伟",
            "text": (
                "所以补贴等于百分之七十乘以四百四十七减十九块五，结果是每月"
                "两百九十九欧二十五分。"
            ),
        },
    ]

    warnings = lint_audio_number_issues(dialogue)

    assert any("Turn 1" in warning and "formula-style math" in warning for warning in warnings)
    assert any("Turn 4" in warning and "formula-style math" in warning for warning in warnings)
    assert any("consecutive number-heavy explanation" in warning for warning in warnings)


def test_lint_audio_number_issues_allows_listener_friendly_summary():
    dialogue = [
        {
            "speaker": "志远",
            "text": (
                "这个补贴你别把它想成数学题。你就记住，Kela先看你这个城市认多少"
                "住房支出，再看你收入高不高。"
            ),
        },
        {
            "speaker": "大伟",
            "text": (
                "对，真正影响金额的主要就是你住哪儿、家里几个人、现在收入怎么样。"
            ),
        },
        {
            "speaker": "志远",
            "text": (
                "像一个人住、收入不高的话，一个月拿到两三百欧左右并不奇怪，"
                "具体金额直接去官网计算器算。"
            ),
        },
    ]

    assert lint_audio_number_issues(dialogue) == []


def test_lint_audio_number_issues_allows_single_actionable_threshold():
    dialogue = [
        {
            "speaker": "大伟",
            "text": "如果你的税前收入每月增加超过四百欧，就记得主动通知Kela社保局。",
        }
    ]

    assert lint_audio_number_issues(dialogue) == []


def test_detect_unknown_audio_names_returns_leftover_latin_names():
    dialogue = [
        {"speaker": "大伟", "text": "如果你住在赫尔辛基问题不大。"},
        {"speaker": "志远", "text": "但Xanadu这种地名如果没进词典，就该被抓出来。"},
    ]

    assert detect_unknown_audio_names(dialogue, "finland") == ["Xanadu"]


def test_warn_and_record_unknown_audio_names_records_db_and_prints(monkeypatch, capsys):
    dialogue = [
        {"speaker": "大伟", "text": "先看看Xanadu和Zyxville这些地名怎么念。"},
    ]
    calls: list[tuple[str, object, list[str]]] = []

    class FakeDB:
        def __init__(self, _path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def record_unknown_nouns(self, region, report_date, names):
            calls.append((region, report_date, names))

    monkeypatch.setattr("newsbot.research.pipeline.Database", FakeDB)

    unknown = _warn_and_record_unknown_audio_names(dialogue, region="finland")

    out = capsys.readouterr().out
    assert unknown == ["Xanadu", "Zyxville"]
    assert calls and calls[0][0] == "finland"
    assert calls[0][2] == ["Xanadu", "Zyxville"]
    assert "Unknown audio names:" in out
    assert "Xanadu" in out
    assert "Zyxville" in out


# ── Structural lint tests


def test_lint_script_structure_removes_empty_turns():
    dialogue = [
        {"speaker": "大伟", "text": "你好"},
        {"speaker": "志远", "text": ""},
        {"speaker": "大伟", "text": "  "},
        {"speaker": "志远", "text": "继续"},
    ]
    cleaned, warnings = lint_script_structure(dialogue, ("大伟", "志远"))
    assert len(cleaned) == 2
    assert cleaned[0]["text"] == "你好"
    assert cleaned[1]["text"] == "继续"
    assert sum("empty turn removed" in w for w in warnings) == 2


def test_lint_script_structure_fixes_speaker_mismatch():
    dialogue = [
        {"speaker": "未知主持人", "text": "你好"},
        {"speaker": "志远", "text": "你好"},
    ]
    cleaned, warnings = lint_script_structure(dialogue, ("大伟", "志远"))
    assert cleaned[0]["speaker"] == "大伟"
    assert any("unknown speaker" in w for w in warnings)


def test_lint_script_structure_warns_overlong_turns():
    dialogue = [
        {"speaker": "大伟", "text": "短"},
        {"speaker": "志远", "text": "很长" * 200},
    ]
    _, warnings = lint_script_structure(dialogue, ("大伟", "志远"))
    assert any("chars" in w for w in warnings)


def test_lint_script_structure_passes_clean_dialogue():
    dialogue = [
        {"speaker": "大伟", "text": "你好"},
        {"speaker": "志远", "text": "你好"},
    ]
    cleaned, warnings = lint_script_structure(dialogue, ("大伟", "志远"))
    assert len(cleaned) == 2
    assert warnings == []


def test_strip_inline_citations_removes_numeric_article_markers():
    text = (
        "第一段说明一般规则[1][2]。\n\n"
        "第二段补充学生例外[4, 6]，并提醒收入限制[7]。"
    )

    cleaned = strip_inline_citations(text)

    assert cleaned == "第一段说明一般规则。\n\n第二段补充学生例外，并提醒收入限制。"


def test_build_podcast_system_prompt_uses_shared_host_metadata():
    prompt = build_podcast_system_prompt(get_daily_host_pair("primary"), target_minutes=15)

    assert "两位主持人以轻松自然的对话方式" in prompt
    assert "中文内容编辑和音频制作人，在芬兰生活7年" in prompt
    assert "护理与生活服务从业者，在芬兰生活5年" in prompt
    assert "像熟悉的搭档在喝咖啡聊天" in prompt
