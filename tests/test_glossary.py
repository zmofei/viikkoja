"""Tests for the proper noun glossary module."""

import pytest

from newsbot.glossary import (
    all_known_names,
    detect_unknown_names,
    format_glossary_for_audio,
    format_glossary_for_text,
    load_glossary,
    normalize_audio_text,
)

# ── Fixtures


@pytest.fixture()
def sample_glossary():
    return {
        "cities": {
            "Helsinki": {"zh": "赫尔辛基", "tag": ""},
            "Tampere": {"zh": "坦佩雷", "tag": ""},
            "Lapland": {"zh": "拉普兰", "tag": "地区"},
        },
        "companies": {
            "Nordea": {"zh": "北欧联合银行", "tag": "银行"},
            "Nokia": {"zh": "诺基亚", "tag": ""},
        },
        "organizations": {
            "KELA": {"zh": "社会保险局", "tag": "社保局"},
            "Business Finland": {"zh": "芬兰商务促进局", "tag": "商务促进局"},
        },
        "politicians": {
            "Petteri Orpo": {"zh": "奥尔波", "tag": "总理"},
        },
        "parties": {
            "SDP": {"zh": "社民党", "tag": "社民党"},
        },
    }


# ── load_glossary


def test_load_glossary_finland():
    glossary = load_glossary("finland")
    assert "cities" in glossary
    assert "companies" in glossary
    assert "Helsinki" in glossary["cities"]
    assert glossary["cities"]["Helsinki"]["zh"] == "赫尔辛基"


def test_load_glossary_missing_region():
    assert load_glossary("nonexistent_region") == {}


# ── all_known_names


def test_all_known_names(sample_glossary):
    names = all_known_names(sample_glossary)
    # Full names
    assert "Helsinki" in names
    assert "Nordea" in names
    assert "KELA" in names
    assert "SDP" in names
    assert "Business Finland" in names
    # Individual words from multi-word names
    assert "Petteri" in names
    assert "Orpo" in names
    assert "Business" in names
    assert "Finland" in names


# ── format_glossary_for_text


def test_format_text_keeps_original_names(sample_glossary):
    result = format_glossary_for_text(sample_glossary)
    assert "Helsinki" in result
    assert "Nordea" in result
    assert "KELA" in result
    # Should instruct to keep original, not translate
    assert "赫尔辛基" in result  # mentioned as negative example
    assert "original" in result.lower()


def test_format_text_empty_glossary():
    assert format_glossary_for_text({}) == ""


# ── format_glossary_for_audio


def test_format_audio_appends_tags(sample_glossary):
    result = format_glossary_for_audio(sample_glossary)
    assert "Nordea → Nordea银行" in result
    assert "KELA → KELA社保局" in result
    assert "Lapland → 拉普兰地区" in result


def test_format_audio_city_names_use_chinese_forms(sample_glossary):
    result = format_glossary_for_audio(sample_glossary)
    assert "Helsinki → 赫尔辛基" in result
    assert "Tampere → 坦佩雷" in result


def test_format_audio_non_city_without_tag_keeps_original(sample_glossary):
    result = format_glossary_for_audio(sample_glossary)
    assert "Nokia →" not in result


def test_normalize_audio_text_replaces_city_names(sample_glossary):
    text = "如果你住在Tampere或者Helsinki，规则会不一样。"
    result = normalize_audio_text(text, sample_glossary)
    assert result == "如果你住在坦佩雷或者赫尔辛基，规则会不一样。"


def test_normalize_audio_text_prefers_longer_multi_word_matches(sample_glossary):
    text = "Business Finland和Lapland今年都被提到了。"
    result = normalize_audio_text(text, sample_glossary)
    assert result == "Business Finland商务促进局和拉普兰地区今年都被提到了。"


def test_format_audio_empty_glossary():
    assert format_glossary_for_audio({}) == ""


# ── detect_unknown_names


def test_detect_finds_unknown_names(sample_glossary):
    text = "Finnair宣布新航线，从Helsinki飞往Rovaniemi"
    unknown = detect_unknown_names(text, sample_glossary)
    assert "Finnair" in unknown
    assert "Rovaniemi" in unknown
    # Helsinki is known
    assert "Helsinki" not in unknown


def test_detect_ignores_known_names(sample_glossary):
    text = "Nordea银行和Nokia今天发布了新消息"
    unknown = detect_unknown_names(text, sample_glossary)
    assert "Nordea" not in unknown
    assert "Nokia" not in unknown


def test_detect_ignores_short_words(sample_glossary):
    text = "EU和AI是常见缩写"
    unknown = detect_unknown_names(text, sample_glossary)
    assert "EU" not in unknown
    assert "AI" not in unknown


def test_detect_ignores_common_skip_words(sample_glossary):
    text = "YLE报道了GDP增长和NATO会议"
    unknown = detect_unknown_names(text, sample_glossary)
    assert "YLE" not in unknown
    assert "GDP" not in unknown
    assert "NATO" not in unknown


def test_detect_handles_multi_word_names(sample_glossary):
    text = "Business Finland今天宣布了新计划"
    unknown = detect_unknown_names(text, sample_glossary)
    # Both "Business" and "Finland" are known from "Business Finland"
    assert "Business" not in unknown
    assert "Finland" not in unknown


def test_detect_returns_sorted_unique(sample_glossary):
    text = "Wärtsilä和Wärtsilä又出现了，还有Finnair"
    unknown = detect_unknown_names(text, sample_glossary)
    assert unknown == sorted(set(unknown))


def test_detect_empty_text(sample_glossary):
    assert detect_unknown_names("", sample_glossary) == []


def test_detect_no_foreign_words(sample_glossary):
    assert detect_unknown_names("今天天气很好", sample_glossary) == []


# ── Integration: glossary_finland.json structure


def test_glossary_finland_structure():
    """Verify the Finland glossary file has valid structure."""
    glossary = load_glossary("finland")
    expected_categories = {"cities", "companies", "organizations", "politicians", "parties"}
    assert set(glossary.keys()) == expected_categories

    for category, entries in glossary.items():
        for name, info in entries.items():
            assert "zh" in info, f"{category}/{name} missing 'zh' key"
            assert "tag" in info, f"{category}/{name} missing 'tag' key"
            assert isinstance(info["zh"], str), f"{category}/{name} 'zh' must be string"
            assert isinstance(info["tag"], str), f"{category}/{name} 'tag' must be string"
