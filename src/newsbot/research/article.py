"""Article renderer: final script + sources → Chinese HTML article."""

import logging
from pathlib import Path

import jinja2

from newsbot.research.models import Episode

logger = logging.getLogger(__name__)

_TEMPLATE_DIR = Path(__file__).parent / "templates"


def _get_jinja_env() -> jinja2.Environment:
    from newsbot.generate.templates import _md_to_html

    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(_TEMPLATE_DIR)),
        autoescape=True,
    )
    env.filters["md_to_html"] = _md_to_html
    return env


def render_article(episode: Episode) -> str:
    """Render the final script as an HTML article."""
    if not episode.final_script_md:
        raise ValueError("No final script to render")

    env = _get_jinja_env()
    template = env.get_template("episode_article.html.j2")

    # Build source footnotes
    footnotes = []
    for i, s in enumerate(episode.sources, 1):
        footnotes.append({
            "index": i,
            "url": s.url,
            "title": s.title,
            "source_class": s.source_class,
        })

    html = template.render(
        topic=episode.brief.topic if episode.brief else "",
        audience=episode.brief.audience if episode.brief else "",
        content_md=episode.final_script_md,
        sources=footnotes,
        interviews=[
            {"speaker": iv.speaker, "type": iv.type}
            for iv in episode.interviews
        ],
        episode_id=episode.id,
    )

    logger.info("Rendered article: %d characters", len(html))
    return html
