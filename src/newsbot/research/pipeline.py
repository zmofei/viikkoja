"""Pipeline orchestrator: runs steps in sequence, respects gates."""

import json
import logging
from datetime import date

import click

from newsbot.config import settings
from newsbot.db import Database
from newsbot.research.episode import (
    advance_status,
    load_episode,
    require_status,
    save_episode,
)

logger = logging.getLogger(__name__)


def _warn_and_record_unknown_audio_names(
    dialogue: list[dict],
    *,
    region: str,
) -> list[str]:
    """Record unknown spoken proper nouns for glossary review and warn operators."""
    from newsbot.research.podcast_script import detect_unknown_audio_names

    unknown = detect_unknown_audio_names(dialogue, region)
    if not unknown:
        return []

    with Database(settings.db_path) as db:
        db.record_unknown_nouns(region, date.today(), unknown)

    click.echo("\nUnknown audio names:")
    click.echo("  Add these to glossary_finland.json or patch the script before TTS.")
    for name in unknown:
        click.echo(f"  - {name}")
    return unknown


async def run_collect(episode_id: str, *, force: bool = False):
    """Step 2: Collect sources from seed URLs + follow links."""
    from newsbot.research.researcher import collect_sources

    ep = load_episode(episode_id)
    require_status(ep, {"brief", "researched"})

    if not ep.brief or not ep.brief.approved:
        raise click.ClickException(
            "Brief not approved. Edit brief.json and set "
            '"approved": true'
        )

    if not ep.brief.seed_urls:
        raise click.ClickException("No seed URLs in brief")

    sources = await collect_sources(
        ep.brief.seed_urls,
        existing_sources=ep.sources if not force else None,
        allowed_domains=ep.brief.allowed_domains,
        max_follow_pages=ep.brief.max_follow_pages,
        max_depth=ep.brief.max_depth,
        topic=ep.brief.topic,
        force=force,
    )
    ep.sources = sources
    advance_status(ep, "researched")

    seed_count = sum(1 for s in sources if s.is_seed)
    followed_count = len(sources) - seed_count
    click.echo(
        f"Collected {len(sources)} source(s) "
        f"({seed_count} seeds, {followed_count} followed)"
    )
    return ep


def run_interview_audio(episode_id: str, audio_path: str, speaker: str):
    """Step 3a: Ingest audio interview."""
    from newsbot.research.interview import ingest_audio

    ep = load_episode(episode_id)
    material = ingest_audio(audio_path, speaker)
    ep.interviews.append(material)
    save_episode(ep)

    click.echo(f"Added transcript from {speaker} ({len(material.content)} chars)")
    return ep


def run_interview_text(episode_id: str, text_path: str, speaker: str):
    """Step 3b: Ingest text interview."""
    from newsbot.research.interview import ingest_text

    ep = load_episode(episode_id)
    material = ingest_text(text_path, speaker)
    ep.interviews.append(material)
    save_episode(ep)

    click.echo(f"Added notes from {speaker} ({len(material.content)} chars)")
    return ep


def run_interview_interactive(episode_id: str, speaker: str):
    """Step 3c: Guided Q&A interview."""
    from newsbot.research.interview import ingest_guided_qa

    ep = load_episode(episode_id)
    material = ingest_guided_qa(ep.brief.topic, speaker)
    ep.interviews.append(material)
    save_episode(ep)

    click.echo(f"Added Q&A from {speaker}")
    return ep


def run_verify(episode_id: str, force: bool = False):
    """Step 4: Build and freeze evidence pack."""
    from newsbot.research.verifier import build_evidence_pack

    ep = load_episode(episode_id)
    require_status(ep, {"researched"})

    if not ep.sources and not ep.interviews:
        raise click.ClickException("No sources or interviews to verify")

    evidence = build_evidence_pack(ep, force=force)
    ep.evidence = evidence
    advance_status(ep, "verified")

    click.echo(
        f"Evidence frozen: {len(evidence.claims)} claims, "
        f"{len(evidence.direct_quotes)} quotes"
    )
    return ep


def run_write(episode_id: str):
    """Steps 5-6: Generate outline + draft."""
    from newsbot.research.writer import generate_draft, generate_outline

    ep = load_episode(episode_id)
    require_status(ep, {"verified"})

    if ep.brief and ep.brief.sensitive and not ep.evidence.frozen:
        raise click.ClickException(
            "Sensitive topic: evidence must be reviewed. "
            "Run 'verify' first."
        )

    outline = generate_outline(ep)
    ep.outline = outline
    save_episode(ep)

    draft = generate_draft(ep)
    ep.drafts.append(draft)
    advance_status(ep, "drafted")

    click.echo(f"Outline: {len(outline.sections)} sections")
    click.echo(f"Draft v{draft.version}: {len(draft.content_md)} chars")
    return ep


def run_critique(episode_id: str):
    """Step 7: Score the latest draft.

    Threshold logic:
      >= 9.0  → auto-pass regardless of Claude's redirect
      < 5.0   → always redirect to research
      5.0-8.9 → respect Claude's judgment
    """
    from newsbot.research.critic import critique_draft

    ep = load_episode(episode_id)
    require_status(ep, {"drafted", "revised"})

    score = critique_draft(ep)

    # Apply score thresholds
    if score.total >= 9.0:
        score.redirect_to = None  # auto-pass
    elif score.total < 5.0:
        score.redirect_to = "research"  # fundamentally broken

    ep.critiques.append(score)
    advance_status(ep, "critiqued")

    click.echo(f"Score: {score.total:.1f}/10")
    if score.redirect_to:
        click.echo(f"Redirect: → {score.redirect_to}")
    else:
        click.echo("Pass! Ready for approval.")
    return ep


def run_revise(episode_id: str):
    """Step 8: Revise draft based on critique."""
    from newsbot.research.writer import revise_draft

    ep = load_episode(episode_id)
    require_status(ep, {"critiqued"})

    if not ep.critiques:
        raise click.ClickException("No critique found. Run 'critique' first.")

    latest_critique = ep.critiques[-1]
    draft = revise_draft(ep, latest_critique)
    ep.drafts.append(draft)
    advance_status(ep, "revised")

    click.echo(f"Revised draft v{draft.version}: {len(draft.content_md)} chars")
    return ep


def run_render(episode_id: str, *, intro_note: str = ""):
    """Step 10: Generate article HTML + podcast script + TTS audio."""
    from newsbot.research.article import render_article
    from newsbot.research.podcast_script import (
        fix_short_turns,
        generate_podcast_script,
        lint_audio_number_issues,
    )

    ep = load_episode(episode_id)
    require_status(ep, {"approved", "published"})

    # Article
    html = render_article(ep)
    ep.article_html = html

    # Podcast script (structural lint runs inside generate_podcast_script)
    dialogue = generate_podcast_script(ep, intro_note=intro_note)

    # Auto-fix short turns before saving/TTS
    dialogue, short_fixes = fix_short_turns(dialogue)
    for fix in short_fixes:
        logger.info("Research script auto-fix: %s", fix)

    ep_dir = settings.episodes_dir / ep.id
    script_path = ep_dir / "podcast_script.json"
    script_path.write_text(
        json.dumps(dialogue, ensure_ascii=False, indent=2)
    )

    # Human-readable transcript
    transcript_lines = []
    for turn in dialogue:
        transcript_lines.append(f"{turn['speaker']}: {turn['text']}")
    (ep_dir / "podcast_script.txt").write_text("\n\n".join(transcript_lines))
    audio_warnings = lint_audio_number_issues(dialogue)
    _warn_and_record_unknown_audio_names(dialogue, region=ep.region)

    save_episode(ep)

    click.echo(f"Article: {len(html)} chars")
    click.echo(f"Podcast script: {len(dialogue)} turns")
    if audio_warnings:
        click.echo("\nAudio review warnings:")
        for warning in audio_warnings:
            click.echo(f"  - {warning}")
    click.echo(f"\nOutputs in: data/episodes/{ep.id}/")

    # TTS is a separate step — can be run with existing audio pipeline
    click.echo(
        "\nTo generate podcast audio, use the ByteDance TTS "
        "pipeline with the generated podcast_script.json"
    )

    advance_status(ep, "published")
    return ep


async def run_tts(episode_id: str):
    """Generate podcast MP3 from podcast_script.json via ByteDance TTS."""
    from newsbot.generate.bytedance import generate_scripted_news_audio
    from newsbot.research.podcast_script import select_research_host_pair

    ep = load_episode(episode_id)
    ep_dir = settings.episodes_dir / ep.id
    script_path = ep_dir / "podcast_script.json"

    if not script_path.exists():
        raise click.ClickException(
            "No podcast_script.json found. Run 'render' first."
        )

    dialogue = json.loads(script_path.read_text())
    _warn_and_record_unknown_audio_names(dialogue, region=ep.region)

    # Map speaker names → voice IDs (same pair used during script generation)
    host_pair = select_research_host_pair(ep.id)
    missing = host_pair.missing_voice_names()
    if missing:
        joined = ", ".join(missing)
        raise click.ClickException(
            f"Voice IDs not configured for: {joined}. "
            "Set the corresponding voice env vars in .env."
        )

    voice_map = host_pair.voice_map()
    nlp_texts = [
        {"speaker": voice_map[turn["speaker"]], "text": turn["text"]}
        for turn in dialogue
    ]

    click.echo(f"Generating TTS audio for {len(dialogue)} turns...")
    result = await generate_scripted_news_audio(
        nlp_texts,
        speakers=host_pair.voice_ids,
        use_head_music=False,
        use_tail_music=False,
    )

    output_path = ep_dir / "podcast.mp3"

    # Save per-turn segments for patching
    from pathlib import Path as _Path

    from newsbot.generate.audio import save_segments, stitch_with_music

    segments_dir = ep_dir / "segments"
    save_segments(
        segments_dir, result.segments, dialogue, speaker_key="speaker",
    )

    # Crossfade with research music
    music = _Path(__file__).parent.parent / "assets" / "research.mp3"
    if music.exists():
        import tempfile

        from newsbot.generate.audio import ffmpeg_concat

        seg_files = [segments_dir / f"round_{i:03d}.mp3" for i in range(len(result.segments))]
        with tempfile.TemporaryDirectory() as tmpdir:
            speech_path = _Path(tmpdir) / "speech.mp3"
            ffmpeg_concat(seg_files, speech_path)
            stitch_with_music(speech_path, music, output_path, crossfade_s=3.0)
    else:
        output_path.write_bytes(result.audio)

    click.echo(f"Podcast audio: {output_path} ({output_path.stat().st_size} bytes)")
    return ep


async def run_full_pipeline(episode_id: str):
    """Run the full pipeline with automatic critique loop."""
    ep = load_episode(episode_id)

    # Collect
    if ep.status == "brief":
        ep = await run_collect(episode_id)

    # Verify
    ep = load_episode(episode_id)
    if ep.status == "researched":
        ep = run_verify(episode_id)

    # Write
    ep = load_episode(episode_id)
    if ep.status == "verified":
        ep = run_write(episode_id)

    # Critique + revision loop (hard stop after max_revisions)
    max_revisions = settings.research_max_revisions
    for i in range(max_revisions):
        ep = load_episode(episode_id)
        if ep.status in ("drafted", "revised"):
            ep = run_critique(episode_id)

        ep = load_episode(episode_id)
        if ep.status == "critiqued":
            latest = ep.critiques[-1]
            if latest.redirect_to == "writing":
                click.echo(f"Revision {i + 1}/{max_revisions}...")
                ep = run_revise(episode_id)
            elif latest.redirect_to == "research":
                click.echo(
                    "Critic says evidence is weak. "
                    "Add more sources and re-run."
                )
                return ep
            else:
                break
    else:
        # Exhausted all revisions without passing
        click.echo(
            f"\nHard stop: {max_revisions} revisions exhausted "
            f"without passing. Human review required."
        )

    click.echo(
        f"\nPipeline paused at '{ep.status}'. "
        f"Review the latest draft and run:\n"
        f"  newsbot research approve --episode {episode_id}\n"
        f"  newsbot research render --episode {episode_id}"
    )
    return ep
