"""WeChat Official Account (公众号) distribution via MP API."""

import json
import logging
import re

import httpx

from newsbot.article_groups import build_article_groups
from newsbot.config import settings
from newsbot.distribute.report_titles import strip_markdown_links
from newsbot.generate.templates import get_template_env
from newsbot.models import DailyReport
from newsbot.regions.base import get_region

logger = logging.getLogger(__name__)

WECHAT_API = "https://api.weixin.qq.com/cgi-bin"
EMOJI_RE = re.compile(r"[\U0001F1E6-\U0001F1FF\U0001F300-\U0001FAFF\u2600-\u27BF\u200D\uFE0F]+")


def _get_access_token() -> str:
    """Return a pre-fetched token from env, or fetch a fresh one.

    CI can use a pre-fetched NEWSBOT_WECHAT_TOKEN when the token endpoint
    requires an IP-whitelisted caller.
    """
    import os

    prefetched = os.environ.get("NEWSBOT_WECHAT_TOKEN", "")
    if prefetched:
        logger.info("Using pre-fetched WeChat access token")
        return prefetched

    resp = httpx.get(
        f"{WECHAT_API}/token",
        params={
            "grant_type": "client_credential",
            "appid": settings.wechat_appid,
            "secret": settings.wechat_appsecret,
        },
        timeout=10,
    )
    resp.raise_for_status()
    data = resp.json()
    if "access_token" not in data:
        raise RuntimeError(f"WeChat token error: {data}")
    return data["access_token"]


def _extract_hero_url(report: DailyReport) -> str | None:
    """Extract Unsplash hero image URL from report HTML."""
    match = re.search(r'class="hero"[^>]*>\s*<img\s+[^>]*src="([^"]+)"', report.full_report_html)
    return match.group(1) if match else None


def _upload_cover_image(token: str, image_url: str) -> str:
    """Download image and upload as permanent WeChat material. Returns media_id."""
    img_resp = httpx.get(image_url, timeout=30, follow_redirects=True)
    img_resp.raise_for_status()

    ct = img_resp.headers.get("content-type", "image/jpeg")
    ext = "jpg" if "jpeg" in ct or "jpg" in ct else "png"

    resp = httpx.post(
        f"{WECHAT_API}/material/add_material",
        params={"access_token": token, "type": "image"},
        files={"media": (f"cover.{ext}", img_resp.content, ct)},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if "media_id" not in data:
        raise RuntimeError(f"WeChat image upload error: {data}")
    logger.info("Uploaded cover image: %s", data["media_id"])
    return data["media_id"]


def _render_content(report: DailyReport) -> str:
    """Render WeChat-compatible HTML content from report data."""
    env = get_template_env()
    template = env.get_template("wechat.html.j2")

    all_articles: list[dict] = []
    if report.categories_json:
        try:
            data = json.loads(report.categories_json)
            all_articles = data.get("all_articles", [])
        except json.JSONDecodeError:
            logger.warning("Failed to parse categories_json for WeChat")
    article_groups = build_article_groups(all_articles, get_region(report.region).categories)

    idiom = None
    if report.idiom_json:
        try:
            idiom = json.loads(report.idiom_json)
        except json.JSONDecodeError:
            pass

    return template.render(
        date=report.date,
        highlights=report.highlights_md,
        all_articles=all_articles,
        article_groups=article_groups,
        article_count=report.article_count,
        base_url=settings.base_url,
        stem=report.date.isoformat(),
        idiom=idiom,
    )


def _strip_emoji(text: str) -> str:
    text = EMOJI_RE.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def _build_wechat_metadata(report: DailyReport) -> tuple[str, str]:
    """Build emoji-free WeChat title and digest."""
    date_str = report.date.strftime("%d.%m")

    # Use first highlight as headline for a clickable title.
    parts = re.split(r"(?:^|\n+)\d+\.\s+", report.highlights_md.strip())
    first_item = parts[1].split("\n", 1)[0] if len(parts) > 1 else ""
    headline = strip_markdown_links(first_item)
    clean_headline = _strip_emoji(headline)

    if clean_headline:
        title = f"{clean_headline} | 此刻 {date_str}"
    else:
        title = f"此刻 {date_str} · {report.article_count}条芬兰新闻"

    # WeChat title limit is 64 chars.
    if len(title) > 64:
        title = title[:61] + "..."

    digest = clean_headline[:120] if clean_headline else title
    return title, digest


def _create_draft(
    token: str, title: str, content: str,
    thumb_media_id: str, digest: str, source_url: str,
) -> str:
    """Create a draft article. Returns media_id of the draft."""
    resp = httpx.post(
        f"{WECHAT_API}/draft/add",
        params={"access_token": token},
        json={
            "articles": [
                {
                    "title": title,
                    "author": "此刻 VIIKKOJA.FI",
                    "digest": digest,
                    "show_cover_pic": 0,
                    "content": content,
                    "content_source_url": source_url,
                    "thumb_media_id": thumb_media_id,
                    "need_open_comment": 0,
                    "only_fans_can_comment": 0,
                }
            ]
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if "media_id" not in data:
        raise RuntimeError(f"WeChat draft creation error: {data}")
    return data["media_id"]


def _freepublish(token: str, media_id: str) -> str:
    """Submit draft for publishing. Returns publish_id."""
    resp = httpx.post(
        f"{WECHAT_API}/freepublish/submit",
        params={"access_token": token},
        json={"media_id": media_id},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("errcode", 0) != 0:
        raise RuntimeError(f"WeChat freepublish error: {data}")
    return data.get("publish_id", "")


def publish_wechat(report: DailyReport) -> bool:
    """Publish report to WeChat Official Account.

    Returns True on success. Skips gracefully if credentials are not set.
    """
    if not settings.wechat_appid or not settings.wechat_appsecret:
        logger.warning("NEWSBOT_WECHAT_APPID/APPSECRET not set, skipping WeChat")
        return False

    token = _get_access_token()

    # ── Upload cover image
    hero_url = _extract_hero_url(report)
    if not hero_url:
        logger.warning("No hero image in report HTML, skipping WeChat publish")
        return False
    thumb_media_id = _upload_cover_image(token, hero_url)

    # ── Render content
    content = _render_content(report)

    # ── Build metadata
    stem = report.date.isoformat()
    source_url = f"{settings.base_url}/reports/{stem}.html?utm_source=wechat"
    title, digest = _build_wechat_metadata(report)

    # ── Create draft → publish
    draft_media_id = _create_draft(token, title, content, thumb_media_id, digest, source_url)
    logger.info("WeChat draft created: %s", draft_media_id)

    try:
        publish_id = _freepublish(token, draft_media_id)
        logger.info("WeChat freepublish submitted: %s", publish_id)
    except RuntimeError as e:
        # 48001 = api unauthorized (unverified 订阅号 lacks freepublish)
        logger.warning("WeChat freepublish unavailable: %s", e)
        logger.info("Draft ready — publish manually from mp.weixin.qq.com")

    return True
