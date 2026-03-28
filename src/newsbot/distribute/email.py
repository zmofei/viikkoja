import json
import logging
import re
import time
from urllib.parse import quote

import resend

from newsbot.article_groups import build_article_groups
from newsbot.config import settings
from newsbot.distribute.report_titles import strip_markdown_links
from newsbot.generate.templates import get_template_env
from newsbot.models import DailyReport
from newsbot.regions.base import get_region

logger = logging.getLogger(__name__)



def _get_resend_contacts() -> list[str]:
    """Fetch active subscriber emails from Resend Contacts API."""
    resend.api_key = settings.resend_api_key
    resp = resend.Contacts.list()
    emails: list[str] = []
    for contact in resp.get("data", []):
        if not contact.get("unsubscribed", False):
            emails.append(contact["email"])
    return emails


def send_newsletter(report: DailyReport, to_override: str | None = None) -> int:
    """Send report email. Returns count sent.

    Args:
        report: The daily report to send.
        to_override: If set, send only to this address (for testing).
            Bypasses email_enabled check and subscriber list lookup.
    """
    if not settings.resend_api_key:
        logger.warning("NEWSBOT_RESEND_API_KEY not set, skipping email")
        return 0

    if to_override:
        emails = [to_override]
    else:
        if not settings.email_enabled:
            logger.warning("NEWSBOT_EMAIL_ENABLED is false, skipping email")
            return 0
        emails = _get_resend_contacts()
        if not emails:
            logger.warning("No active contacts in Resend, skipping email")
            return 0

    # Render email template
    env = get_template_env()
    template = env.get_template("email.html.j2")

    # Read all_articles from report's stored categories_json
    all_articles = []
    if report.categories_json:
        try:
            data = json.loads(report.categories_json)
            all_articles = data.get("all_articles", [])
        except json.JSONDecodeError:
            logger.warning("Failed to parse categories_json for email")
    article_groups = build_article_groups(all_articles, get_region(report.region).categories)

    stem = report.stem
    idiom = None
    if report.idiom_json:
        try:
            idiom = json.loads(report.idiom_json)
        except json.JSONDecodeError:
            logger.warning("Failed to parse idiom JSON for email, skipping idiom block")

    template_vars = dict(
        date=report.date,
        highlights=report.highlights_md,
        all_articles=all_articles,
        article_groups=article_groups,
        article_count=report.article_count,
        base_url=settings.base_url,
        stem=stem,
        idiom=idiom,
    )

    # Use first highlight as subject and keep a fixed Finland flag prefix.
    date_str = report.date.strftime("%d-%m-%Y")
    parts = re.split(r"(?:^|\n+)\d+\.\s+", report.highlights_md.strip())
    first_item = parts[1].split("\n", 1)[0] if len(parts) > 1 else ""
    headline = strip_markdown_links(first_item)
    # Strip inline emoji from the headline to avoid client-specific rendering issues.
    headline = re.sub(
        r"[\U0001f300-\U0001faff\U00002702-\U000027b0\U0000fe00-\U0000fe0f\U0000200d]+",
        "", headline,
    ).strip()
    if headline:
        subject = f"🇫🇮 {headline}"
    else:
        subject = f"🇫🇮 此刻 {date_str}"

    # Edition-specific sender name
    if report.edition == "evening":
        sender_name = "周观晚报"
    else:
        sender_name = "周观早报"
    email_from = re.sub(r"^[^<]+", f"{sender_name} ", settings.email_from)
    resend.api_key = settings.resend_api_key
    unsub_base = settings.subscribe_api.rstrip("/")

    sent = 0
    for email in emails:
        try:
            unsub_url = f"{unsub_base}/unsubscribe?email={quote(email)}"
            html = template.render(**template_vars, unsubscribe_url=unsub_url)
            payload = {
                "from": email_from,
                "to": [email],
                "subject": subject,
                "html": html,
            }
            if settings.email_reply_to:
                payload["reply_to"] = settings.email_reply_to
            resend.Emails.send(payload)
            sent += 1
            if sent < len(emails):
                time.sleep(1.0)
        except Exception as e:
            logger.error("Failed to send to %s: %s", email, e)

    return sent
