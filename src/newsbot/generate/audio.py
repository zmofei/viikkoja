"""Audio generation — app-authored script via ByteDance, idiom via edge-tts.

Pipeline:
  1. Generate a daily script with an LLM
  2. Send that script to ByteDance action=3 for news MP3
  3. If idiom exists → edge-tts segments → idiom MP3
  4. Stitch: news + idiom via ffmpeg concat
"""

import json
import logging
import os
import subprocess
import tempfile
from pathlib import Path
from typing import NamedTuple

import edge_tts

from newsbot.generate.bytedance import generate_scripted_news_audio
from newsbot.generate.daily_hosts import resolve_report_host_pair
from newsbot.generate.daily_script import (
    dialogue_to_nlp_texts,
    generate_daily_dialogue,
    save_daily_dialogue_artifacts,
)
from newsbot.generate.templates import strip_bold
from newsbot.models import DailyReport
from newsbot.research.podcast_script import fix_short_turns, lint_audio_number_issues

logger = logging.getLogger(__name__)

# ── Voices (edge-tts — idiom section only)
VOICE_CHINESE = "zh-CN-XiaoxiaoNeural"
VOICE_FINNISH = "fi-FI-NooraNeural"

ASSETS_DIR = Path(__file__).parent.parent / "assets"
SCENARIO_NUMS = ["一", "二", "三", "四"]


class AudioResult(NamedTuple):
    path: str
    duration: str  # "MM:SS"
    size: int  # bytes


def _report_stem(report: DailyReport) -> str:
    """File stem: YYYY-MM-DD or YYYY-MM-DD-evening."""
    return report.stem


def _script_json_path(report: DailyReport, artifacts_dir: Path) -> Path:
    """Return the saved daily script artifact path for this report."""
    return artifacts_dir / "reports" / f"{_report_stem(report)}.script.json"


def _load_saved_dialogue(script_path: Path, host_names: tuple[str, str]) -> list[dict]:
    """Load a previously saved daily dialogue artifact for audio-only reruns."""
    if not script_path.exists():
        raise FileNotFoundError(
            f"Saved daily script not found: {script_path}. "
            "Run `newsbot generate --skip-audio` first, or omit --reuse-script."
        )

    try:
        payload = json.loads(script_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Saved daily script is invalid JSON: {script_path}") from exc

    if not isinstance(payload, list) or not payload:
        raise ValueError(f"Saved daily script must be a non-empty JSON array: {script_path}")

    allowed_hosts = set(host_names)
    dialogue: list[dict] = []
    for index, turn in enumerate(payload, start=1):
        if not isinstance(turn, dict):
            raise ValueError(f"Saved daily script turn {index} must be an object")

        host = str(turn.get("host") or "").strip()
        text = str(turn.get("text") or "").strip()
        if not host or not text:
            raise ValueError(f"Saved daily script turn {index} must include host and text")
        if host not in allowed_hosts:
            expected = ", ".join(host_names)
            raise ValueError(
                f"Saved daily script turn {index} uses unknown host '{host}'. "
                f"Expected one of: {expected}"
            )
        dialogue.append({"host": host, "text": text})

    return dialogue


# ── Public API


async def generate_audio(
    report: DailyReport,
    output_dir: Path,
    *,
    artifacts_dir: Path | None = None,
    recent_reports: list[DailyReport] | None = None,
    script_provider: str | None = None,
    script_model: str | None = None,
    reuse_saved_script: bool = False,
) -> AudioResult:
    """Generate daily audio: app-authored script + ByteDance news + edge-tts idiom."""
    output_path = output_dir / "reports" / f"{_report_stem(report)}.mp3"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    _artifacts_dir = artifacts_dir or output_dir

    idiom = json.loads(report.idiom_json) if report.idiom_json else None
    host_pair = resolve_report_host_pair(report)
    missing = host_pair.missing_voice_names()
    if missing:
        joined = ", ".join(missing)
        raise RuntimeError(f"Daily audio host voices are not configured for: {joined}")

    if reuse_saved_script:
        script_path = _script_json_path(report, _artifacts_dir)
        dialogue = _load_saved_dialogue(script_path, host_pair.host_names)
        logger.info(
            "Reusing saved daily script from %s: %d turns, %d chars",
            script_path,
            len(dialogue),
            sum(len(turn["text"]) for turn in dialogue),
        )
    else:
        script_result = generate_daily_dialogue(
            report,
            recent_reports=recent_reports,
            provider=script_provider,
            model=script_model,
        )
        artifacts_reports_dir = _artifacts_dir / "reports"
        artifacts_reports_dir.mkdir(parents=True, exist_ok=True)
        script_paths = save_daily_dialogue_artifacts(
            script_result,
            artifacts_reports_dir / _report_stem(report),
            artifacts_dir=_artifacts_dir,
        )
        dialogue = script_result.dialogue
        logger.info(
            "Daily script %s/%s saved to %s and %s",
            script_result.provider,
            script_result.model,
            script_paths["json"],
            script_paths["text"],
        )

    dialogue, short_fixes = fix_short_turns(dialogue, speaker_key="host")
    for fix in short_fixes:
        logger.info("Daily script auto-fix: %s", fix)

    for warning in lint_audio_number_issues(dialogue):
        logger.warning("Daily audio review: %s", warning)

    nlp_texts = dialogue_to_nlp_texts(dialogue, host_pair)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)

        # ── 1. News section via ByteDance action=3 (no built-in music)
        result = await generate_scripted_news_audio(
            nlp_texts,
            speakers=host_pair.voice_ids,
            use_head_music=False,
            use_tail_music=False,
        )
        news_path = tmp / "news.mp3"
        news_path.write_bytes(result.audio)
        logger.info(
            "ByteDance news from scripted dialogue: %d turns, %d KB, %.1fs",
            len(nlp_texts),
            len(result.audio) // 1024,
            result.elapsed,
        )

        # Save per-turn segments for patching (private artifacts)
        segments_dir = _artifacts_dir / "reports" / f"{_report_stem(report)}.segments"
        save_segments(segments_dir, result.segments, dialogue)

        # ── 2. Idiom section via edge-tts (if present)
        parts_to_stitch: list[Path] = [news_path]

        if idiom:
            # Short silence transition (not the full outro jingle)
            transition = tmp / "transition.mp3"
            _generate_silence(transition, duration_s=0.3)
            parts_to_stitch.append(transition)

            idiom_path = tmp / "idiom.mp3"
            await _render_idiom(idiom, idiom_path, tmp)
            parts_to_stitch.append(idiom_path)

        # ── 3. Combine speech content
        if len(parts_to_stitch) == 1:
            speech_path = news_path
        else:
            speech_path = tmp / "speech.mp3"
            ffmpeg_concat(parts_to_stitch, speech_path)

        # ── 4. Crossfade with intro/outro music
        music_name = "evening.mp3" if report.edition == "evening" else "morning.mp3"
        music = ASSETS_DIR / music_name
        if music.exists():
            stitch_with_music(speech_path, music, output_path, crossfade_s=3.0)
        else:
            _copy_file(speech_path, output_path)

    duration = _get_duration(output_path)
    size = os.path.getsize(output_path)
    return AudioResult(path=str(output_path), duration=duration, size=size)


# ── Idiom rendering (edge-tts)


async def _render_idiom(idiom: dict, output: Path, tmpdir: Path) -> None:
    """Render Finnish idiom section to MP3 via edge-tts + ffmpeg."""
    parts: list[Path] = []
    idx = 0

    def next_path(label: str) -> Path:
        nonlocal idx
        p = tmpdir / f"idiom_{idx:03d}_{label}.mp3"
        idx += 1
        return p

    # Jingle (transition from news)
    jingle = ASSETS_DIR / "jingle.mp3"
    if jingle.exists():
        parts.append(jingle)

    # Intro
    p = next_path("intro")
    await _tts(p, "今日芬兰语一句话。", VOICE_CHINESE)
    parts.append(p)

    # Silence + Finnish expression + silence
    p = next_path("sil")
    _generate_silence(p)
    parts.append(p)

    expression = strip_bold(idiom["expression"])
    p = next_path("expression_fi")
    await _tts(p, expression, VOICE_FINNISH)
    parts.append(p)

    p = next_path("sil")
    _generate_silence(p)
    parts.append(p)

    # Chinese meaning
    literal = idiom["literal_zh"]
    meaning = idiom["meaning_zh"]
    meaning_text = f'字面意思是"{literal}"，实际意思是"{meaning}"。'
    p = next_path("meaning")
    await _tts(p, meaning_text, VOICE_CHINESE)
    parts.append(p)

    # Scenarios
    for i, s in enumerate(idiom.get("scenarios", [])):
        zh = SCENARIO_NUMS[i] if i < len(SCENARIO_NUMS) else str(i + 1)

        p = next_path(f"ctx_{i}")
        await _tts(p, f"第{zh}个场景，{s['context_zh']}", VOICE_CHINESE)
        parts.append(p)

        p = next_path("sil")
        _generate_silence(p)
        parts.append(p)

        fi_text = strip_bold(s["finnish"])
        p = next_path(f"fi_{i}")
        await _tts(p, fi_text, VOICE_FINNISH)
        parts.append(p)

        p = next_path("sil")
        _generate_silence(p)
        parts.append(p)

        p = next_path(f"tr_{i}")
        await _tts(p, s["translation_zh"], VOICE_CHINESE)
        parts.append(p)

    # Closing
    p = next_path("long_sil")
    _generate_silence(p, duration_s=0.5)
    parts.append(p)

    p = next_path("closing")
    await _tts(p, "以上是今天的芬兰语一句话和新闻摘要，感谢收听。", VOICE_CHINESE)
    parts.append(p)

    # Concat idiom segments
    ffmpeg_concat(parts, output, reencode=True)


# ── Helpers


async def _tts(path: Path, text: str, voice: str) -> None:
    """Generate a single edge-tts segment."""
    comm = edge_tts.Communicate(text, voice)
    await comm.save(str(path))


def _generate_silence(path: Path, duration_s: float = 0.2) -> None:
    """Generate silence MP3 via ffmpeg."""
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=24000:cl=mono",
            "-t",
            str(duration_s),
            "-ar",
            "24000",
            "-ac",
            "1",
            "-b:a",
            "48k",
            str(path),
        ],
        capture_output=True,
    )


def ffmpeg_concat(parts: list[Path], output: Path, *, reencode: bool = False) -> None:
    """Concatenate MP3 files via ffmpeg concat demuxer."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        for p in parts:
            f.write(f"file '{p.resolve()}'\n")
        list_file = Path(f.name)

    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
    ]
    if reencode:
        cmd.extend(["-ar", "24000", "-ac", "1", "-b:a", "48k"])
    else:
        # Re-encode to produce a proper Xing/LAME header so browsers can seek
        cmd.extend(["-codec:a", "libmp3lame", "-qscale:a", "2"])
    cmd.extend(["-write_xing", "1", str(output)])

    subprocess.run(cmd, capture_output=True)
    list_file.unlink()


def save_segments(
    segments_dir: Path,
    segments: list[bytes],
    dialogue: list[dict],
    *,
    speaker_key: str = "host",
) -> None:
    """Save per-turn audio segments and manifest for patching."""
    segments_dir.mkdir(parents=True, exist_ok=True)

    manifest = []
    for i, audio in enumerate(segments):
        seg_path = segments_dir / f"round_{i:03d}.mp3"
        seg_path.write_bytes(audio)
        turn = dialogue[i] if i < len(dialogue) else {}
        manifest.append({
            "round": i,
            speaker_key: turn.get(speaker_key, ""),
            "text": turn.get("text", ""),
            "file": seg_path.name,
        })

    manifest_path = segments_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info("Saved %d segments to %s", len(segments), segments_dir)


def stitch_with_music(
    speech_path: Path,
    music_path: Path,
    output_path: Path,
    *,
    crossfade_s: float = 3.0,
) -> None:
    """Crossfade intro music → speech → outro music."""
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(music_path),      # 0: intro
            "-i", str(speech_path),     # 1: speech
            "-i", str(music_path),      # 2: outro
            "-filter_complex",
            f"[0][1]acrossfade=d={crossfade_s}:c1=tri:c2=nofade[intro_speech];"
            f"[intro_speech][2]acrossfade=d={crossfade_s}:c1=nofade:c2=tri[out]",
            "-map", "[out]",
            "-ar", "24000", "-ac", "1",
            "-codec:a", "libmp3lame", "-b:a", "48k",
            "-write_xing", "1",
            str(output_path),
        ],
        capture_output=True,
    )


def _copy_file(src: Path, dst: Path) -> None:
    """Copy a file (used when no stitching needed)."""
    dst.write_bytes(src.read_bytes())


def _get_duration(mp3_path: Path) -> str:
    """Get MP3 duration as 'MM:SS' via ffprobe."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_entries",
                "format=duration",
                str(mp3_path),
            ],
            capture_output=True,
            text=True,
        )
        seconds = float(json.loads(result.stdout)["format"]["duration"])
        minutes = int(seconds) // 60
        secs = int(seconds) % 60
        return f"{minutes}:{secs:02d}"
    except Exception:
        return "5:00"
