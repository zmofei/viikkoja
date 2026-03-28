import json

from newsbot.research import writer as writer_module
from newsbot.research.models import (
    Brief,
    Claim,
    CritiqueScore,
    Draft,
    Episode,
    EvidencePack,
    ResearchSource,
)


def _make_episode() -> Episode:
    return Episode(
        id="2026-03-20-test",
        brief=Brief(topic="测试专题"),
        evidence=EvidencePack(
            topic="测试专题",
            audience="芬兰华人",
            claims=[Claim(text="赫尔辛基的租金通常更高", confidence="high")],
        ),
        sources=[
            ResearchSource(
                url="https://example.com/one",
                title="Source One",
                source_class="primary",
            ),
            ResearchSource(
                url="https://example.com/two",
                title="Source Two",
                source_class="primary",
            ),
        ],
    )


def test_generate_draft_prompt_uses_numbered_sources(monkeypatch):
    episode = _make_episode()
    captured: dict[str, object] = {}

    monkeypatch.setattr(writer_module, "get_client", lambda: object())
    monkeypatch.setattr(writer_module.settings, "research_cheap_model", "test-model")
    monkeypatch.setattr(
        writer_module,
        "load_glossary",
        lambda region: {
            "cities": {
                "Helsinki": {"zh": "赫尔辛基", "tag": ""},
                "Turku": {"zh": "图尔库", "tag": ""},
            }
        },
    )

    def fake_call_with_retry(client, model, messages, temperature):
        captured["model"] = model
        captured["messages"] = messages
        return "正文[1]"

    monkeypatch.setattr(writer_module, "call_with_retry", fake_call_with_retry)

    draft = writer_module.generate_draft(episode)

    assert draft.content_md == "正文[1]"
    messages = captured["messages"]
    assert "Never write the literal placeholder [N]" in messages[0]["content"]
    assert "numeric source citations like [1], [2], or [1][3]" in messages[0]["content"]
    assert "赫尔辛基（Helsinki）" in messages[0]["content"]
    assert "rather than slashes such as /" in messages[0]["content"]
    assert "Sources:\n[1] https://example.com/one — Source One" in messages[1]["content"]
    assert "[2] https://example.com/two — Source Two" in messages[1]["content"]
    assert "City naming guidance:\n- 赫尔辛基（Helsinki）" in messages[1]["content"]


def test_revise_draft_prompt_includes_sources_and_citation_rules(monkeypatch):
    episode = _make_episode()
    episode.drafts = [Draft(version=1, content_md="旧稿[1]")]
    critique = CritiqueScore(
        factual_accuracy=8,
        source_quality=8,
        clarity=8,
        narrative_flow=8,
        audience_fit=8,
        spoken_naturalness=8,
        revision_instructions="补上遗漏的引用。",
    )
    captured: dict[str, object] = {}

    monkeypatch.setattr(writer_module, "get_client", lambda: object())
    monkeypatch.setattr(writer_module.settings, "research_cheap_model", "test-model")
    monkeypatch.setattr(
        writer_module,
        "load_glossary",
        lambda region: {
            "cities": {
                "Helsinki": {"zh": "赫尔辛基", "tag": ""},
                "Turku": {"zh": "图尔库", "tag": ""},
            }
        },
    )

    def fake_call_with_retry(client, model, messages, temperature):
        captured["model"] = model
        captured["messages"] = messages
        return "修订稿[1][2]"

    monkeypatch.setattr(writer_module, "call_with_retry", fake_call_with_retry)

    draft = writer_module.revise_draft(episode, critique)

    assert draft.content_md == "修订稿[1][2]"
    messages = captured["messages"]
    assert "Preserve existing numeric citations like [1], [2], [1][3]" in messages[0]["content"]
    assert "Never write the literal placeholder [N]" in messages[0]["content"]
    assert "赫尔辛基（Helsinki）" in messages[0]["content"]
    assert "rather than slashes such as /" in messages[0]["content"]
    user_prompt = messages[1]["content"]
    assert "Sources:\n[1] https://example.com/one — Source One" in user_prompt
    assert "[2] https://example.com/two — Source Two" in user_prompt
    assert "City naming guidance:\n- 赫尔辛基（Helsinki）" in user_prompt
    critique_block = json.dumps(
        critique.model_dump(),
        ensure_ascii=False,
        indent=2,
        default=str,
    )
    assert critique_block in user_prompt
