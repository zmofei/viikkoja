"""WeChat group chat message generator.

Produces a short, conversational plain-text message summarising the day's
news for copy-pasting into WeChat groups.  The message body is LLM-composed
so the tone and structure vary naturally from day to day.
"""

import logging
import re
from pathlib import Path

import resend

from newsbot.config import settings
from newsbot.distribute.report_titles import strip_markdown_links
from newsbot.llm import call_with_retry, get_client
from newsbot.models import DailyReport

logger = logging.getLogger(__name__)

# ── Prompt -------------------------------------------------------------------

GROUP_MSG_SYSTEM_PROMPT = """\
你是芬兰华人新闻群的群友，每天在群里分享当天芬兰新闻。

要求：
- 总长度控制在80字以内（不含链接行）
- 自然地提到1-2条最有意思的新闻
- 带一个让人想回复的问题或轻松话题
- 像发微信一样，不要任何标题、开头套话、emoji标签
- 不要用"大家好"、"今日分享"、"早安"这类套话开头
- 每天风格要有变化，不要总是同一种句式
- 可以用的风格变化：
  · 先抛问题再说新闻
  · 一句话把两条新闻串起来
  · 用反问句开头
  · 直接聊某个话题然后带出新闻
  · 偶尔加一点幽默或感慨
- 直接输出消息正文，不要加任何引号或说明
"""

GROUP_MSG_USER_PROMPT = """\
今日芬兰新闻要点：

{highlights_plain}

请写一条微信群消息。
"""


# ── Highlight extraction -----------------------------------------------------

_EMOJI_RE = re.compile(r"[\U0001f300-\U0001faff\U00002600-\U000027bf\ufe0f\u200d]+")


def _highlights_to_plain(highlights_md: str) -> str:
    """Strip markdown formatting from highlights into plain text bullets."""
    text = strip_markdown_links(highlights_md)
    text = _EMOJI_RE.sub("", text)
    # Collapse multiple whitespace / blank lines
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def _extract_articles_plain(report: DailyReport) -> str:
    """Build a plain-text summary of highlights for the LLM prompt."""
    return _highlights_to_plain(report.highlights_md)


# ── LLM call -----------------------------------------------------------------


def generate_group_message(report: DailyReport) -> str:
    """Generate a WeChat group chat message for today's report.

    Returns the full message including the trailing report link.
    """
    highlights_plain = _extract_articles_plain(report)
    if not highlights_plain:
        logger.warning("No highlights available for group message")
        return ""

    client = get_client()
    body = call_with_retry(
        client,
        model=settings.scoring_model,
        messages=[
            {"role": "system", "content": GROUP_MSG_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": GROUP_MSG_USER_PROMPT.format(
                    highlights_plain=highlights_plain,
                ),
            },
        ],
        temperature=0.9,
    ).strip()

    if not body:
        logger.warning("LLM returned empty group message")
        return ""

    # Strip quotes the LLM might wrap around the message
    if (body.startswith('"') and body.endswith('"')) or (
        body.startswith("\u201c") and body.endswith("\u201d")
    ):
        body = body[1:-1].strip()

    report_url = f"{settings.base_url}/reports/{report.stem}.html"
    return f"{body}\n\n\U0001f3a7 {report_url}"


# ── Email delivery -----------------------------------------------------------


def send_group_message_email(message: str, recipient: str) -> bool:
    """Send the group message as a plain-text email to *recipient*.

    Returns True on success.
    """
    if not settings.resend_api_key:
        logger.warning("NEWSBOT_RESEND_API_KEY not set, cannot send group message email")
        return False

    resend.api_key = settings.resend_api_key

    # Short, recognisable subject for easy inbox search
    date_str = ""
    # Try to grab the date from the message URL
    url_match = re.search(r"/(\d{4}-\d{2}-\d{2})", message)
    if url_match:
        parts = url_match.group(1).split("-")
        date_str = f"{parts[1]}-{parts[2]}"

    subject = f"\u7fa4\u6d88\u606f {date_str}".strip()  # 群消息 MM-DD

    try:
        resend.Emails.send(
            {
                "from": re.sub(r"^[^<]+", "微信 ", settings.email_from),
                "to": [recipient],
                "subject": subject,
                "text": message,
            }
        )
        return True
    except Exception as e:
        logger.error("Failed to send group message email: %s", e)
        return False


# ── File output --------------------------------------------------------------


def save_group_message(message: str, artifacts_dir: Path, stem: str) -> Path:
    """Write the group message to a .group-msg.txt file and return the path."""
    reports_dir = artifacts_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / f"{stem}.group-msg.txt"
    path.write_text(message, encoding="utf-8")
    return path
