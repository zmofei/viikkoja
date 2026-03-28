"""Episode lifecycle: create, load, save, list, advance status.

Episodes are stored as files on disk (source of truth) with a lightweight
DB index for querying by status/region.
"""

import json
import logging
from datetime import datetime
from pathlib import Path

import click

from newsbot.research.models import (
    Brief,
    CritiqueScore,
    Draft,
    Episode,
    EvidencePack,
    InterviewMaterial,
    Outline,
    ResearchSource,
)

logger = logging.getLogger(__name__)


def _episodes_dir() -> Path:
    from newsbot.config import settings
    return settings.episodes_dir


def _episode_dir(episode_id: str) -> Path:
    return _episodes_dir() / episode_id


# ── Filesystem helpers

def _write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _read_json(path: Path):
    if not path.exists():
        return None
    return json.loads(path.read_text())


# ── Create

def create_episode(
    topic: str,
    audience: str = "芬兰华人",
    tone: str = "informative",
    seed_urls: list[str] | None = None,
    must_cover: list[str] | None = None,
    must_avoid: list[str] | None = None,
    region: str = "finland",
    url_slug: str = "",
) -> Episode:
    """Create a new episode with a brief."""
    slug = datetime.now().strftime("%Y-%m-%d") + "-" + _slugify(topic)
    ep_dir = _episode_dir(slug)

    if ep_dir.exists():
        raise click.ClickException(f"Episode directory already exists: {ep_dir}")

    brief = Brief(
        topic=topic,
        url_slug=url_slug,
        audience=audience,
        tone=tone,
        seed_urls=seed_urls or [],
        must_cover=must_cover or [],
        must_avoid=must_avoid or [],
    )

    episode = Episode(id=slug, region=region, brief=brief)

    # Write to disk
    ep_dir.mkdir(parents=True, exist_ok=True)
    _write_json(ep_dir / "brief.json", brief.model_dump())
    _write_json(ep_dir / "meta.json", {
        "id": episode.id,
        "region": episode.region,
        "status": episode.status,
        "created_at": episode.created_at.isoformat(),
        "updated_at": episode.updated_at.isoformat(),
    })

    logger.info("Created episode: %s", slug)
    return episode


# ── Load

def load_episode(episode_id: str) -> Episode:
    """Load an episode from disk."""
    ep_dir = _episode_dir(episode_id)
    if not ep_dir.exists():
        raise click.ClickException(f"Episode not found: {episode_id}")

    meta = _read_json(ep_dir / "meta.json") or {}
    brief_data = _read_json(ep_dir / "brief.json")
    evidence_data = _read_json(ep_dir / "evidence.json")
    outline_data = _read_json(ep_dir / "outline.json")

    # Load sources
    sources = []
    sources_dir = ep_dir / "sources"
    if sources_dir.exists():
        for cls in ("primary", "secondary", "community"):
            data = _read_json(sources_dir / f"{cls}.json")
            if data:
                sources.extend(ResearchSource(**s) for s in data)

    # Load interviews
    interviews = []
    interviews_dir = ep_dir / "interviews"
    if interviews_dir.exists():
        for f in sorted(interviews_dir.glob("*.json")):
            data = _read_json(f)
            if data:
                interviews.append(InterviewMaterial(**data))

    # Load drafts
    drafts = []
    drafts_dir = ep_dir / "drafts"
    if drafts_dir.exists():
        for f in sorted(drafts_dir.glob("draft_v*.md")):
            version = int(f.stem.split("_v")[1])
            drafts.append(Draft(
                version=version,
                content_md=f.read_text(),
            ))

    # Load critiques
    critiques = []
    critiques_dir = ep_dir / "critiques"
    if critiques_dir.exists():
        for f in sorted(critiques_dir.glob("critique_v*.json")):
            data = _read_json(f)
            if data:
                critiques.append(CritiqueScore(**data))

    # Load final script
    final_script_md = None
    final_path = ep_dir / "final_script.md"
    if final_path.exists():
        final_script_md = final_path.read_text()

    # Load article HTML
    article_html = None
    article_path = ep_dir / "article.html"
    if article_path.exists():
        article_html = article_path.read_text()

    # Audio path
    audio_path = None
    podcast_path = ep_dir / "podcast.mp3"
    if podcast_path.exists():
        audio_path = str(podcast_path)

    return Episode(
        id=meta.get("id", episode_id),
        region=meta.get("region", "finland"),
        status=meta.get("status", "brief"),
        brief=Brief(**brief_data) if brief_data else None,
        sources=sources,
        interviews=interviews,
        evidence=EvidencePack(**evidence_data) if evidence_data else None,
        outline=Outline(**outline_data) if outline_data else None,
        drafts=drafts,
        critiques=critiques,
        final_script_md=final_script_md,
        article_html=article_html,
        audio_path=audio_path,
        created_at=(
            datetime.fromisoformat(meta["created_at"])
            if "created_at" in meta else datetime.now()
        ),
        updated_at=(
            datetime.fromisoformat(meta["updated_at"])
            if "updated_at" in meta else datetime.now()
        ),
    )


# ── Save

def save_episode(episode: Episode):
    """Persist episode state to disk."""
    ep_dir = _episode_dir(episode.id)
    ep_dir.mkdir(parents=True, exist_ok=True)

    episode.updated_at = datetime.now()

    # Meta
    _write_json(ep_dir / "meta.json", {
        "id": episode.id,
        "region": episode.region,
        "status": episode.status,
        "created_at": episode.created_at.isoformat(),
        "updated_at": episode.updated_at.isoformat(),
    })

    # Brief
    if episode.brief:
        _write_json(ep_dir / "brief.json", episode.brief.model_dump())

    # Sources (grouped by class)
    if episode.sources:
        sources_dir = ep_dir / "sources"
        grouped: dict[str, list] = {}
        for s in episode.sources:
            grouped.setdefault(s.source_class, []).append(s.model_dump())
        for cls, items in grouped.items():
            _write_json(sources_dir / f"{cls}.json", items)

    # Interviews
    if episode.interviews:
        interviews_dir = ep_dir / "interviews"
        for iv in episode.interviews:
            _write_json(interviews_dir / f"{iv.id}.json", iv.model_dump())

    # Evidence
    if episode.evidence:
        _write_json(ep_dir / "evidence.json", episode.evidence.model_dump())

    # Outline
    if episode.outline:
        _write_json(ep_dir / "outline.json", episode.outline.model_dump())

    # Drafts
    if episode.drafts:
        drafts_dir = ep_dir / "drafts"
        drafts_dir.mkdir(parents=True, exist_ok=True)
        for d in episode.drafts:
            (drafts_dir / f"draft_v{d.version}.md").write_text(d.content_md)

    # Critiques
    if episode.critiques:
        critiques_dir = ep_dir / "critiques"
        for c in episode.critiques:
            idx = episode.critiques.index(c) + 1
            _write_json(critiques_dir / f"critique_v{idx}.json", c.model_dump())

    # Final script
    if episode.final_script_md:
        (ep_dir / "final_script.md").write_text(episode.final_script_md)

    # Article HTML
    if episode.article_html:
        (ep_dir / "article.html").write_text(episode.article_html)


# ── Status management

def require_status(episode: Episode, required: str | set[str]):
    """Raise if episode is not in one of the required statuses."""
    if isinstance(required, str):
        required = {required}
    if episode.status not in required:
        raise click.ClickException(
            f"Episode '{episode.id}' is in status '{episode.status}', "
            f"expected one of: {', '.join(sorted(required))}"
        )


def advance_status(episode: Episode, new_status: str):
    """Update episode status and save."""
    episode.status = new_status
    save_episode(episode)
    logger.info("Episode %s → %s", episode.id, new_status)


# ── List

def list_episodes(
    region: str | None = None,
    status: str | None = None,
) -> list[dict]:
    """List episodes from disk, optionally filtered."""
    eps_dir = _episodes_dir()
    if not eps_dir.exists():
        return []

    results = []
    for d in sorted(eps_dir.iterdir()):
        if not d.is_dir():
            continue
        meta = _read_json(d / "meta.json")
        if not meta:
            continue
        if region and meta.get("region") != region:
            continue
        if status and meta.get("status") != status:
            continue

        brief = _read_json(d / "brief.json")
        results.append({
            "id": meta.get("id", d.name),
            "region": meta.get("region", ""),
            "status": meta.get("status", ""),
            "topic": brief.get("topic", "") if brief else "",
            "created_at": meta.get("created_at", ""),
            "updated_at": meta.get("updated_at", ""),
        })

    return results


# ── Helpers

def _slugify(text: str) -> str:
    """Simple slugify: lowercase, replace spaces/special chars with hyphens."""
    import re
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_]+", "-", slug)
    slug = re.sub(r"-+", "-", slug)
    return slug[:50].strip("-")
