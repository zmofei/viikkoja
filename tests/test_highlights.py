from newsbot.generate.highlights import (
    build_audio_brief_length_guidance,
    build_highlight_length_guidance,
    link_refs,
)


def test_build_highlight_length_guidance_keeps_page_highlights_concise():
    guidance = build_highlight_length_guidance(4)

    assert "12-16 sentences across all 4 highlights" in guidance
    assert "around 3-4 sentences" in guidance
    assert "Keep every highlight within 2-5 sentences." in guidance


def test_build_audio_brief_length_guidance_keeps_six_item_days_substantial():
    guidance = build_audio_brief_length_guidance(6)

    assert "24-30 sentences across all 6 items" in guidance
    assert "2-3 items should be around 5-6 sentences" in guidance
    assert "the remaining items can stay around 2-3 sentences" in guidance
    assert "Do not give every item equal depth." in guidance
    assert "Keep every item within 2-6 sentences." in guidance


def test_link_refs_removes_refs_when_article_url_is_missing():
    highlights_md = "1. **标题一** [1]\n摘要一\n\n2. **标题二** [2]\n摘要二"

    linked = link_refs(
        highlights_md,
        [{"url": ""}, {"url": "https://example.com/story-2"}],
    )

    assert "[1]" not in linked
    assert "**标题一**\n" in linked
    assert "[[2]](https://example.com/story-2)" in linked
