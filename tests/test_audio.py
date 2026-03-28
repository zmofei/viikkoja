import json
from types import SimpleNamespace

import pytest

from newsbot.generate import audio as audio_module
from newsbot.generate.audio import AudioResult
from newsbot.generate.daily_hosts import get_daily_host_pair
from tests.factories import make_daily_dialogue_result, make_daily_report
from tests.fakes import FakeScriptedAudioResult


def test_audio_result_fields():
    """AudioResult NamedTuple has path, duration, size fields."""
    result = AudioResult(path="/foo.mp3", duration="3:45", size=12345)
    assert result.path == "/foo.mp3"
    assert result.duration == "3:45"
    assert result.size == 12345


@pytest.mark.anyio
async def test_generate_audio_copies_news_audio_when_no_idiom(monkeypatch, tmp_path):
    report = make_daily_report(idiom_json=None)
    script_result = make_daily_dialogue_result()
    artifacts_path = tmp_path / "reports" / report.date.isoformat()

    monkeypatch.setattr(
        audio_module,
        "generate_daily_dialogue",
        lambda *args, **kwargs: script_result,
    )
    monkeypatch.setattr(
        audio_module,
        "save_daily_dialogue_artifacts",
        lambda result, output_base, artifacts_dir=None: {
            "json": artifacts_path.with_suffix(".script.json"),
            "text": artifacts_path.with_suffix(".script.txt"),
        },
    )
    monkeypatch.setattr(
        audio_module,
        "dialogue_to_nlp_texts",
        lambda dialogue, host_pair: [{"speaker": "speaker-1", "text": "新闻摘要"}],
    )

    async def fake_generate_scripted_news_audio(
        nlp_texts,
        speakers,
        use_head_music,
        use_tail_music,
    ):
        assert nlp_texts == [{"speaker": "speaker-1", "text": "新闻摘要"}]
        assert speakers == get_daily_host_pair("morning").voice_ids
        assert use_head_music is False
        assert use_tail_music is False
        return FakeScriptedAudioResult(audio=b"news-bytes", elapsed=1.5)

    monkeypatch.setattr(
        audio_module,
        "generate_scripted_news_audio",
        fake_generate_scripted_news_audio,
    )
    monkeypatch.setattr(audio_module, "_get_duration", lambda path: "0:09")
    monkeypatch.setattr(audio_module, "save_segments", lambda *a, **kw: None)

    stitch_calls = []

    def fake_stitch(speech, music, output, *, crossfade_s=3.0):
        stitch_calls.append({"music": music.name, "crossfade_s": crossfade_s})
        output.write_bytes(b"stitched-news")

    monkeypatch.setattr(audio_module, "stitch_with_music", fake_stitch)

    result = await audio_module.generate_audio(report, tmp_path)

    assert stitch_calls == [{"music": "morning.mp3", "crossfade_s": 3.0}]
    assert result.duration == "0:09"


@pytest.mark.anyio
async def test_generate_audio_stitches_idiom_section_when_present(monkeypatch, tmp_path):
    idiom = {
        "expression": "**ottaa lusikan kauniiseen käteen**",
        "literal_zh": "把勺子拿到漂亮的手里",
        "meaning_zh": "学会妥协和讲理",
        "scenarios": [{"context_zh": "工作场景", "finnish": "**test**", "translation_zh": "测试"}],
    }
    report = make_daily_report(idiom_json=json.dumps(idiom, ensure_ascii=False))
    script_result = make_daily_dialogue_result()
    concat_calls: list[tuple[list[str], str]] = []
    render_calls: list[tuple[dict, str, str]] = []
    silence_calls: list[tuple[str, float]] = []

    monkeypatch.setattr(
        audio_module,
        "generate_daily_dialogue",
        lambda *args, **kwargs: script_result,
    )
    monkeypatch.setattr(
        audio_module,
        "save_daily_dialogue_artifacts",
        lambda result, output_base, artifacts_dir=None: {
            "json": output_base.with_suffix(".script.json"),
            "text": output_base.with_suffix(".script.txt"),
        },
    )
    monkeypatch.setattr(
        audio_module,
        "dialogue_to_nlp_texts",
        lambda dialogue, host_pair: [{"speaker": "speaker-1", "text": "新闻摘要"}],
    )

    async def fake_generate_scripted_news_audio(*args, **kwargs):
        return SimpleNamespace(
            audio=b"news-bytes", elapsed=1.8, segments=[b"news-bytes"],
        )

    monkeypatch.setattr(
        audio_module,
        "generate_scripted_news_audio",
        fake_generate_scripted_news_audio,
    )
    monkeypatch.setattr(audio_module, "save_segments", lambda *a, **kw: None)
    monkeypatch.setattr(
        audio_module,
        "_generate_silence",
        lambda path, duration_s=0.2: (
            silence_calls.append((path.name, duration_s)),
            path.write_bytes(b"silence"),
        ),
    )

    async def fake_render_idiom(idiom_payload, output, tmpdir):
        render_calls.append((idiom_payload, output.name, tmpdir.name))
        output.write_bytes(b"idiom-bytes")

    monkeypatch.setattr(audio_module, "_render_idiom", fake_render_idiom)

    def fake_concat(parts, output, reencode=False):
        concat_calls.append(([part.name for part in parts], output.name))
        output.write_bytes(b"stitched-audio")

    monkeypatch.setattr(audio_module, "ffmpeg_concat", fake_concat)

    stitch_calls = []

    def fake_stitch(speech, music, output, *, crossfade_s=3.0):
        stitch_calls.append({"music": music.name, "crossfade_s": crossfade_s})
        output.write_bytes(b"final-audio")

    monkeypatch.setattr(audio_module, "stitch_with_music", fake_stitch)
    monkeypatch.setattr(audio_module, "_get_duration", lambda path: "0:22")

    result = await audio_module.generate_audio(report, tmp_path)

    assert silence_calls == [("transition.mp3", 0.3)]
    assert render_calls[0][0]["meaning_zh"] == "学会妥协和讲理"
    # Speech parts concatenated: news + transition + idiom
    assert concat_calls[0][0] == ["news.mp3", "transition.mp3", "idiom.mp3"]
    # Then crossfaded with daily music
    assert stitch_calls == [{"music": "morning.mp3", "crossfade_s": 3.0}]
    assert result.duration == "0:22"


@pytest.mark.anyio
async def test_generate_audio_reuses_saved_script_when_requested(monkeypatch, tmp_path):
    report = make_daily_report(idiom_json=None)
    saved_dialogue = [
        {"host": "大伟", "text": "这是保存下来的第一轮。"},
        {"host": "志远", "text": "这是保存下来的第二轮。"},
    ]
    script_path = tmp_path / "reports" / f"{report.date.isoformat()}.script.json"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(json.dumps(saved_dialogue, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(
        audio_module,
        "generate_daily_dialogue",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not regenerate")),
    )
    monkeypatch.setattr(
        audio_module,
        "save_daily_dialogue_artifacts",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not resave")),
    )
    monkeypatch.setattr(
        audio_module,
        "dialogue_to_nlp_texts",
        lambda dialogue, host_pair: [
            {"speaker": host_pair.voice_ids[0], "text": dialogue[0]["text"]},
            {"speaker": host_pair.voice_ids[1], "text": dialogue[1]["text"]},
        ],
    )

    async def fake_generate_scripted_news_audio(
        nlp_texts,
        speakers,
        use_head_music,
        use_tail_music,
    ):
        assert nlp_texts == [
            {
                "speaker": get_daily_host_pair("morning").voice_ids[0],
                "text": "这是保存下来的第一轮。",
            },
            {
                "speaker": get_daily_host_pair("morning").voice_ids[1],
                "text": "这是保存下来的第二轮。",
            },
        ]
        assert speakers == get_daily_host_pair("morning").voice_ids
        assert use_head_music is False
        assert use_tail_music is False
        return FakeScriptedAudioResult(audio=b"reused-bytes", elapsed=0.8)

    monkeypatch.setattr(
        audio_module,
        "generate_scripted_news_audio",
        fake_generate_scripted_news_audio,
    )
    monkeypatch.setattr(audio_module, "_get_duration", lambda path: "0:11")
    monkeypatch.setattr(audio_module, "save_segments", lambda *a, **kw: None)
    monkeypatch.setattr(
        audio_module, "stitch_with_music",
        lambda speech, music, output, **kw: output.write_bytes(b"stitched"),
    )

    result = await audio_module.generate_audio(report, tmp_path, reuse_saved_script=True)

    assert result.duration == "0:11"


@pytest.mark.anyio
async def test_generate_audio_supports_legacy_backup_pair_id(monkeypatch, tmp_path):
    report = make_daily_report(
        idiom_json=None,
        categories_json=json.dumps(
            {"audio_hosts": {"pair_id": "backup", "label": "大伟 · 志远"}},
            ensure_ascii=False,
        ),
    )
    saved_dialogue = [
        {"host": "大伟", "text": "大家好，欢迎来到此刻晚间版。"},
        {"host": "志远", "text": "大伟和志远今天在处理别的录制安排，这期先由我们接手。"},
        {"host": "大伟", "text": "先看第一条新闻。"},
        {"host": "志远", "text": "这一条和很多家庭都有关系。"},
    ]
    script_path = tmp_path / "reports" / f"{report.date.isoformat()}.script.json"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(json.dumps(saved_dialogue, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(
        audio_module,
        "generate_daily_dialogue",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not regenerate")),
    )
    monkeypatch.setattr(
        audio_module,
        "save_daily_dialogue_artifacts",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not resave")),
    )

    def keep_turns(dialogue, speaker_key="host"):
        return dialogue, []

    monkeypatch.setattr(audio_module, "fix_short_turns", keep_turns)

    captured = {}

    def fake_dialogue_to_nlp_texts(dialogue, host_pair):
        captured["dialogue"] = dialogue
        captured["host_pair"] = host_pair
        return [{"speaker": host_pair.voice_ids[0], "text": turn["text"]} for turn in dialogue]

    monkeypatch.setattr(audio_module, "dialogue_to_nlp_texts", fake_dialogue_to_nlp_texts)

    async def fake_generate_scripted_news_audio(
        nlp_texts,
        speakers,
        use_head_music,
        use_tail_music,
    ):
        assert speakers == get_daily_host_pair("morning").voice_ids
        assert nlp_texts[1]["text"] == "大伟和志远今天在处理别的录制安排，这期先由我们接手。"
        return FakeScriptedAudioResult(audio=b"reused-bytes", elapsed=0.8)

    monkeypatch.setattr(
        audio_module,
        "generate_scripted_news_audio",
        fake_generate_scripted_news_audio,
    )
    monkeypatch.setattr(audio_module, "_get_duration", lambda path: "0:11")
    monkeypatch.setattr(audio_module, "save_segments", lambda *a, **kw: None)
    monkeypatch.setattr(
        audio_module, "stitch_with_music",
        lambda speech, music, output, **kw: output.write_bytes(b"stitched"),
    )

    result = await audio_module.generate_audio(report, tmp_path, reuse_saved_script=True)

    assert result.duration == "0:11"
    assert captured["host_pair"].pair_id == "morning"
    assert captured["dialogue"][1]["text"] == "大伟和志远今天在处理别的录制安排，这期先由我们接手。"


@pytest.mark.anyio
async def test_generate_audio_reuse_saved_script_fails_when_artifact_is_missing(tmp_path):
    report = make_daily_report(idiom_json=None)

    with pytest.raises(FileNotFoundError, match="Saved daily script not found"):
        await audio_module.generate_audio(report, tmp_path, reuse_saved_script=True)


@pytest.mark.anyio
async def test_generate_audio_fails_fast_when_backup_voices_are_missing(monkeypatch, tmp_path):
    report = make_daily_report(
        categories_json=json.dumps(
            {"audio_hosts": {"pair_id": "backup", "label": "大伟 · 志远"}},
            ensure_ascii=False,
        )
    )

    # Force the guard to trigger by making the pair report missing voices
    from newsbot.hosts import HostPair
    monkeypatch.setattr(HostPair, "missing_voice_names", lambda self: ["大伟", "志远"])

    monkeypatch.setattr(
        audio_module,
        "generate_daily_dialogue",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not be called")),
    )

    with pytest.raises(RuntimeError, match="Daily audio host voices are not configured"):
        await audio_module.generate_audio(report, tmp_path)


def test_get_duration_parses_ffprobe_json(monkeypatch, tmp_path):
    mp3_path = tmp_path / "audio.mp3"
    mp3_path.write_bytes(b"mp3")
    monkeypatch.setattr(
        audio_module.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout='{"format":{"duration":"125.4"}}'),
    )

    duration = audio_module._get_duration(mp3_path)

    assert duration == "2:05"


def test_get_duration_falls_back_when_ffprobe_output_is_invalid(monkeypatch, tmp_path):
    mp3_path = tmp_path / "audio.mp3"
    mp3_path.write_bytes(b"mp3")
    monkeypatch.setattr(
        audio_module.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout="not json"),
    )

    duration = audio_module._get_duration(mp3_path)

    assert duration == "5:00"


def test_save_segments_writes_files_and_manifest(tmp_path):
    """save_segments writes per-turn MP3 files and a manifest.json."""
    segments_dir = tmp_path / "segments"
    segments = [b"audio-0", b"audio-1", b"audio-2"]
    dialogue = [
        {"host": "大伟", "text": "第一句话"},
        {"host": "志远", "text": "第二句话"},
        {"host": "大伟", "text": "第三句话"},
    ]

    audio_module.save_segments(segments_dir, segments, dialogue)

    # Per-turn files exist with correct content
    for i, audio in enumerate(segments):
        seg_path = segments_dir / f"round_{i:03d}.mp3"
        assert seg_path.exists()
        assert seg_path.read_bytes() == audio

    # Manifest is valid JSON with correct structure
    manifest = json.loads((segments_dir / "manifest.json").read_text())
    assert len(manifest) == 3
    assert manifest[0] == {"round": 0, "host": "大伟", "text": "第一句话", "file": "round_000.mp3"}
    assert manifest[1]["host"] == "志远"
    assert manifest[2]["round"] == 2


def test_save_segments_uses_custom_speaker_key(tmp_path):
    """save_segments respects speaker_key for research pipeline compatibility."""
    segments_dir = tmp_path / "segments"
    segments = [b"audio-0"]
    dialogue = [{"speaker": "小李", "text": "研究内容"}]

    audio_module.save_segments(
        segments_dir, segments, dialogue, speaker_key="speaker",
    )

    manifest = json.loads((segments_dir / "manifest.json").read_text())
    assert manifest[0]["speaker"] == "小李"
    assert "host" not in manifest[0]


def test_save_segments_handles_more_segments_than_dialogue(tmp_path):
    """save_segments gracefully handles segment count > dialogue length."""
    segments_dir = tmp_path / "segments"
    segments = [b"audio-0", b"audio-1"]
    dialogue = [{"host": "大伟", "text": "唯一一句"}]

    audio_module.save_segments(segments_dir, segments, dialogue)

    manifest = json.loads((segments_dir / "manifest.json").read_text())
    assert len(manifest) == 2
    assert manifest[0]["host"] == "大伟"
    assert manifest[1]["host"] == ""  # fallback for missing dialogue entry
