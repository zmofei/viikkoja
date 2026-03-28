"""Interview ingestion: audio transcription, text paste, guided Q&A."""

import logging
from pathlib import Path

from newsbot.config import settings
from newsbot.research.models import InterviewMaterial

logger = logging.getLogger(__name__)


def ingest_audio(audio_path: str, speaker: str = "interviewee") -> InterviewMaterial:
    """Transcribe audio file using OpenAI Whisper API."""
    from openai import OpenAI

    client = OpenAI(api_key=settings.openai_api_key)
    path = Path(audio_path)

    if not path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    logger.info("Transcribing %s (%d bytes)...", path.name, path.stat().st_size)

    with open(path, "rb") as f:
        transcript = client.audio.transcriptions.create(
            model="whisper-1",
            file=f,
            language="zh",  # hint: expect Chinese or mixed
        )

    content = transcript.text
    logger.info("Transcribed %d characters from %s", len(content), path.name)

    return InterviewMaterial(
        type="transcript",
        speaker=speaker,
        content=content,
        source_file=str(path),
    )


def ingest_text(text_path: str, speaker: str = "interviewee") -> InterviewMaterial:
    """Load interview notes from a text file."""
    path = Path(text_path)
    if not path.exists():
        raise FileNotFoundError(f"Text file not found: {text_path}")

    content = path.read_text()
    logger.info("Loaded %d characters from %s", len(content), path.name)

    return InterviewMaterial(
        type="text_notes",
        speaker=speaker,
        content=content,
        source_file=str(path),
    )


def ingest_guided_qa(
    topic: str,
    speaker: str = "interviewee",
) -> InterviewMaterial:
    """Interactive guided Q&A: LLM generates questions, human types answers."""
    import click

    from newsbot.llm import call_with_retry, get_client

    client = get_client()

    # Generate interview questions
    raw = call_with_retry(
        client,
        model=settings.research_routine_model,
        messages=[
            {"role": "system", "content": (
                "Generate 5-8 interview questions in Chinese for an expert "
                "on the given topic. Questions should extract practical, "
                "actionable information useful for Chinese residents in "
                "Finland. Output one question per line, numbered."
            )},
            {"role": "user", "content": f"Topic: {topic}"},
        ],
        temperature=0.7,
    )

    questions = [q.strip() for q in raw.strip().split("\n") if q.strip()]
    click.echo(f"\n  Generated {len(questions)} questions for '{speaker}':\n")

    qa_pairs = []
    for q in questions:
        click.echo(f"  {q}")
        answer = click.prompt("  Answer", default="(skip)")
        if answer != "(skip)":
            qa_pairs.append(f"Q: {q}\nA: {answer}")
        click.echo()

    content = "\n\n".join(qa_pairs)
    logger.info("Guided Q&A: %d answers from %s", len(qa_pairs), speaker)

    return InterviewMaterial(
        type="guided_qa",
        speaker=speaker,
        content=content,
    )
