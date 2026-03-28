"""Essay podcast TTS: generate MP3 from a pre-written script via ByteDance."""

import json
import logging
from pathlib import Path

from newsbot.hosts import get_daily_host_pair

logger = logging.getLogger(__name__)


def _get_host_pair_and_voice_map():
    host_pair = get_daily_host_pair("backup")
    missing = host_pair.missing_voice_names()
    if missing:
        joined = ", ".join(missing)
        raise RuntimeError(
            f"Voice IDs not configured for: {joined}. "
            "Set NEWSBOT_DAILY_BACKUP_HOST_DAWEI_VOICE and "
            "NEWSBOT_DAILY_BACKUP_HOST_ZHIYUAN_VOICE."
        )
    return host_pair, host_pair.voice_map()


async def generate_essay_audio(
    script_path: Path,
    output_path: Path,
) -> Path:
    """Load podcast_script.json and produce MP3 via ByteDance TTS (action=3)."""
    from newsbot.generate.audio import save_segments
    from newsbot.generate.bytedance import generate_scripted_news_audio
    from newsbot.research.podcast_script import fix_short_turns, lint_audio_number_issues

    dialogue = json.loads(script_path.read_text(encoding="utf-8"))

    # Auto-fix short turns, then lint
    dialogue, short_fixes = fix_short_turns(dialogue, speaker_key="host")
    for fix in short_fixes:
        logger.info("Essay script auto-fix: %s", fix)

    for warning in lint_audio_number_issues(dialogue):
        logger.warning("Audio lint: %s", warning)

    host_pair, voice_map = _get_host_pair_and_voice_map()
    nlp_texts = [
        {"speaker": voice_map[turn["host"]], "text": turn["text"]}
        for turn in dialogue
    ]

    logger.info("Generating TTS audio for %d turns...", len(dialogue))
    result = await generate_scripted_news_audio(
        nlp_texts,
        speakers=host_pair.voice_ids,
        use_head_music=False,
        use_tail_music=False,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Save per-turn segments for patching
    segments_dir = output_path.parent / "segments"
    save_segments(segments_dir, result.segments, dialogue)

    # Stitch: intro + speech segments + outro
    _stitch_with_music(segments_dir, len(result.segments), output_path)

    logger.info(
        "Essay audio: %s (%d KB, %.1fs, %d segments)",
        output_path,
        output_path.stat().st_size // 1024,
        result.elapsed,
        len(result.segments),
    )
    return output_path


ASSETS_DIR = Path(__file__).parent.parent / "assets"


def _stitch_with_music(
    segments_dir: Path,
    num_segments: int,
    output_path: Path,
    *,
    crossfade_s: float = 5.0,
) -> None:
    """Stitch intro + speech segments + outro with crossfade."""
    import tempfile

    from newsbot.generate.audio import ffmpeg_concat, stitch_with_music

    music = ASSETS_DIR / "essay.mp3"
    seg_files = [segments_dir / f"round_{i:03d}.mp3" for i in range(num_segments)]

    if not music.exists():
        ffmpeg_concat(seg_files, output_path)
        return

    with tempfile.TemporaryDirectory() as tmpdir:
        speech_path = Path(tmpdir) / "speech.mp3"
        ffmpeg_concat(seg_files, speech_path)
        stitch_with_music(speech_path, music, output_path, crossfade_s=crossfade_s)


async def patch_essay_audio(
    essay_dir: Path,
    turns: list[int],
) -> Path:
    """Regenerate specific turns and stitch all segments into new audio."""
    from newsbot.generate.bytedance import generate_scripted_news_audio

    segments_dir = essay_dir / "segments"
    manifest_path = segments_dir / "manifest.json"
    script_path = essay_dir / "podcast_script.json"

    if not manifest_path.exists():
        raise FileNotFoundError(
            f"No segments found in {segments_dir}. "
            "Run `newsbot essay tts` first to generate segments."
        )

    dialogue = json.loads(script_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    host_pair, voice_map = _get_host_pair_and_voice_map()

    # Regenerate only the specified turns
    for turn_idx in turns:
        if turn_idx < 0 or turn_idx >= len(dialogue):
            raise ValueError(
                f"Turn {turn_idx} out of range (0-{len(dialogue) - 1})"
            )

        turn = dialogue[turn_idx]
        nlp_texts = [{"speaker": voice_map[turn["host"]], "text": turn["text"]}]

        logger.info(
            "Patching turn %d [%s]: %s",
            turn_idx, turn["host"], turn["text"][:40],
        )
        result = await generate_scripted_news_audio(
            nlp_texts,
            speakers=host_pair.voice_ids,
            use_head_music=False,
            use_tail_music=False,
        )

        # Overwrite segment file
        seg_path = segments_dir / f"round_{turn_idx:03d}.mp3"
        seg_path.write_bytes(
            result.segments[0] if result.segments else result.audio
        )

        # Update manifest
        manifest[turn_idx] = {
            "round": turn_idx,
            "host": turn["host"],
            "text": turn["text"],
            "file": seg_path.name,
        }

    # Write updated manifest
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # Stitch all segments with music
    output_path = essay_dir / "podcast.mp3"
    _stitch_with_music(segments_dir, len(manifest), output_path)

    logger.info(
        "Patched %d turns, stitched %d segments → %s",
        len(turns), len(manifest), output_path,
    )
    return output_path
