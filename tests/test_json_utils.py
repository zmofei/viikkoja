"""Tests for shared LLM JSON parser."""

import pytest

from newsbot.research.json_utils import parse_json_response

# ── Clean JSON (direct parse)


def test_parse_clean_dict():
    raw = '{"key": "value", "num": 42}'
    assert parse_json_response(raw) == {"key": "value", "num": 42}


def test_parse_clean_array():
    raw = '[{"speaker": "A", "text": "hello"}]'
    result = parse_json_response(raw)
    assert isinstance(result, list)
    assert result[0]["speaker"] == "A"


def test_parse_with_whitespace():
    raw = '  \n  {"key": "value"}  \n  '
    assert parse_json_response(raw) == {"key": "value"}


# ── Markdown fences


def test_parse_json_fence():
    raw = '```json\n{"key": "value"}\n```'
    assert parse_json_response(raw) == {"key": "value"}


def test_parse_plain_fence():
    raw = '```\n[{"a": 1}, {"a": 2}]\n```'
    result = parse_json_response(raw)
    assert isinstance(result, list)
    assert len(result) == 2


def test_parse_fence_with_surrounding_text():
    raw = '```json\n{"key": "value"}\n```\nSome trailing text'
    assert parse_json_response(raw) == {"key": "value"}


# ── Array extraction from surrounding text


def test_parse_array_with_preamble():
    raw = 'Here is the dialogue:\n[{"speaker": "A", "text": "hi"}]'
    result = parse_json_response(raw)
    assert isinstance(result, list)
    assert result[0]["text"] == "hi"


def test_parse_array_with_trailing_text():
    raw = '[{"a": 1}]\n\nI hope this helps!'
    result = parse_json_response(raw)
    assert isinstance(result, list)


# ── Object extraction from surrounding text


def test_parse_object_with_preamble():
    raw = 'The result is:\n{"claims": [], "quotes": []}'
    result = parse_json_response(raw)
    assert result == {"claims": [], "quotes": []}


def test_parse_object_with_trailing_text():
    raw = '{"key": "val"}\n\nLet me know if you need changes.'
    assert parse_json_response(raw) == {"key": "val"}


# ── Trailing comma fix


def test_parse_trailing_comma_in_object():
    raw = '{"a": 1, "b": 2,}'
    assert parse_json_response(raw) == {"a": 1, "b": 2}


def test_parse_trailing_comma_in_array():
    raw = '[1, 2, 3,]'
    assert parse_json_response(raw) == [1, 2, 3]


def test_parse_trailing_comma_nested():
    raw = '{"items": [{"x": 1,}, {"x": 2,},],}'
    result = parse_json_response(raw)
    assert result == {"items": [{"x": 1}, {"x": 2}]}


# ── LLM fallback


def test_parse_falls_back_to_llm_repair(monkeypatch):
    """Completely broken JSON triggers LLM repair."""
    def fake_repair(broken):
        return {"fixed": True}

    monkeypatch.setattr(
        "newsbot.research.json_utils._llm_repair_json", fake_repair
    )

    result = parse_json_response("this is not json at all {{{")
    assert result == {"fixed": True}


def test_parse_llm_repair_failure_raises(monkeypatch):
    """If LLM repair also fails, exception propagates."""
    def fake_repair(broken):
        raise ValueError("LLM repair failed")

    monkeypatch.setattr(
        "newsbot.research.json_utils._llm_repair_json", fake_repair
    )

    with pytest.raises(ValueError, match="LLM repair failed"):
        parse_json_response("completely broken")


# ── Edge cases


def test_parse_empty_object():
    assert parse_json_response("{}") == {}


def test_parse_empty_array():
    assert parse_json_response("[]") == []


def test_parse_nested_fences_in_content():
    """JSON containing backticks in string values."""
    raw = '{"code": "use `foo` here"}'
    assert parse_json_response(raw) == {"code": "use `foo` here"}


def test_parse_multiline_json():
    raw = """{
  "claims": [
    {"text": "fact 1", "confidence": "high"},
    {"text": "fact 2", "confidence": "medium"}
  ],
  "quotes": []
}"""
    result = parse_json_response(raw)
    assert len(result["claims"]) == 2


def test_parse_chinese_content():
    """JSON with Chinese characters (common in this codebase)."""
    raw = '{"summary_zh": "住房补贴信息", "key_facts": ["事实一"]}'
    result = parse_json_response(raw)
    assert result["summary_zh"] == "住房补贴信息"


def test_parse_podcast_dialogue_format():
    """The exact format podcast_script.py expects."""
    raw = """[
  {"speaker": "大伟", "text": "大家好"},
  {"speaker": "志远", "text": "今天聊住房补贴"}
]"""
    result = parse_json_response(raw)
    assert isinstance(result, list)
    assert len(result) == 2
    assert result[0]["speaker"] == "大伟"
    assert result[1]["speaker"] == "志远"


def test_parse_podcast_dialogue_with_fence():
    """Podcast script wrapped in markdown fences."""
    raw = """```json
[
  {"speaker": "大伟", "text": "你好"},
  {"speaker": "志远", "text": "你好"}
]
```"""
    result = parse_json_response(raw)
    assert isinstance(result, list)
    assert len(result) == 2
