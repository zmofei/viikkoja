"""Daily audio script generation and benchmarking helpers."""

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TypeVar

import anthropic
import openai

from newsbot.config import settings
from newsbot.generate.calendar_context import get_calendar_context
from newsbot.generate.daily_hosts import (
    HostPair,
    build_host_guidance,
    build_host_output_rule,
    resolve_report_host_pair,
)
from newsbot.generate.prompts import normalize_audio_brief_text
from newsbot.generate.templates import date_seeded_rng
from newsbot.hosts import get_promo_hint, should_include_promo
from newsbot.models import DailyReport

logger = logging.getLogger(__name__)
T = TypeVar("T")

PROVIDER_ALIASES = {
    "anthropic": "anthropic",
    "claude": "anthropic",
    "openai": "openai",
}
ANTHROPIC_TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 529}


@dataclass(frozen=True)
class RetryPolicy:
    """Retry configuration for transient script-generation failures."""

    delays_seconds: tuple[int, ...]

    @property
    def max_attempts(self) -> int:
        return len(self.delays_seconds) + 1


ANTHROPIC_SCRIPT_RETRY_POLICY = RetryPolicy(delays_seconds=(15, 45, 90))
WEAK_CLOSING_OPENER_RE = re.compile(r"^(对|嗯|是|好|那)(?:[，,。]\s*)+")

DAILY_DIALOGUE_SYSTEM_PROMPT = """\
你是「此刻」的脚本编剧。输出直接送 TTS 合成，必须适合朗读。

{host_guidance}

## 听众位置
- 主持人和听众都生活在芬兰
- 不需要向听众介绍"芬兰是什么"——大家都住在这里
- 用"我们""咱们"的口吻谈本地新闻，不要用旁观者视角

## 每期要不一样
这是最重要的一条。每一期都必须听起来跟前一期有明显区别：
- 新闻之间的过渡方式要变化：可以直接切、可以用对比、可以用一句感想带过去
- 两人的主次关系每期微调：不要总是一方先说事实、另一方机械接话
- 句子长短、节奏快慢要随内容自然变化，不要匀速推进
- 收尾方式灵活：可以总结一句、可以挑一条新闻余味收尾、可以互相道别，
  不要每次都是”以上就是今天的新闻，感谢收听”

## 风格
- 6 到 7 分钟的新闻音频，不是长篇播客
- 以信息为主，适度解释和点题，不闲聊、不插科打诨
- 书面语改成口语，但事实、数字、因果关系必须保真
- 不念编号、emoji、引用号、来源链接、markdown

## 事实边界
- 素材就是事实边界，只能基于这些内容改写
- 可以重组、合并、换说法，但不要新增素材里没有的事实
- 不要新增数字、时间、机构动作、政策结果、因果判断
- 温和推断用”可能””意味着””看起来”等谨慎说法
- 自然感来自转场和句式变化，不来自编造背景
- 主持人不表达个人立场或价值判断，不替任何一方站队
- 素材里有的观点可以转述（”报道指出””有人担心”），但不能变成主持人自己的话

## 口语真实感
- 每一轮必须推进内容：补事实、解释影响、做转场、给更具体的观察
- 不能只换个说法重复上一轮
- 口语连接词（”其实””你看””说白了”）每轮最多一个
- 句长随内容变化：短句提醒转场，中句解释，长句留给主线
- 独立轮次，尤其最后两轮，不要用“对，”“嗯，”“好，”“是，”“那，”这类单薄接话起句
- 主持人可以偶尔带出一点和新闻直接相关的生活或工作经验，但只能一小句，不能讲成长段自我介绍
- 不要为了立人设，硬塞“我做什么工作”“我在芬兰多少年”这类信息

## 自然感
不需要加入口误或纠正，保持流畅。

## 避免模型腔
禁用模板句：
“让我们来关注””值得一提的是””总的来说””与此同时”
“可以看到””接下来我们来看””这一事件引发广泛关注”
不要一方说完事实，另一方马上用近义词重复。
不要加无意义寒暄、感叹或捧哏。
不要用旁观者口吻介绍芬兰：
"关注北欧国家芬兰""芬兰，这个北欧国家""位于北欧的芬兰"

## 示例（注意好坏对比）
坏：
甲：接下来我们来看交通这条新闻。
乙：是的，这条新闻值得关注，因为它和很多人有关。

好：
甲：再看交通，西地铁延伸线今年秋天要全开了。
乙：住西边的人最有感，通勤时间可能直接往下掉。

好：
甲：这不只是预算变化，后面可能影响学校和医院怎么分资源。
乙：家里有孩子或者常看公立医疗的，会更早感受到。

## 结构
- 开场：第一句用指定的固定开场白，另一位简短接话，接话内容每期不同
- 正文：覆盖全部新闻，不要平均分配时间
- 选 {deep_story_range} 条主线新闻展开，每条约 {deep_story_turns} 轮
- 其余新闻简洁带过，每条约 {lighter_story_turns} 轮
- 收尾：自然结束，方式每期变化
- 目标总轮数：{turn_budget}
- 每轮 40-{per_turn_limit} 个中文字符，不要写太短的轮次
- 总字数必须在 {total_char_floor}-{total_char_limit} 之间
- 太短会导致音频不足 5 分钟，请确保内容充实

## 输出格式
只输出一个 JSON 数组，不加解释文字或 markdown 代码块。
{{“host”: “某位主持人名字”, “text”: “...”}}

{host_output_rule}
- text 必须是可直接朗读的完整句子
"""

DAILY_DIALOGUE_USER_PROMPT = """\
请把下面的素材改写成「此刻」双人音频脚本。

关键要求：
- 第一句固定：「{opening_line}」\
由{opener}说出，星期几可说可不说
{calendar_context_line}\
- 覆盖全部新闻，主线展开、其余简洁
- 素材是唯一事实来源——不要补充素材里没有的数字、时间或因果
- 宁可少说一句，也不要编造背景
- 引用标记只用于理解，不要念出来

音频提纲素材：
{source_text}

{recent_context_block}
"""


@dataclass
class DailyDialogueResult:
    """A generated daily script plus enough metadata to compare vendors."""

    provider: str
    model: str
    system_prompt: str
    user_prompt: str
    host_pair_id: str
    host_names: tuple[str, str]
    dialogue: list[dict]
    elapsed: float
    input_tokens: int | None = None
    output_tokens: int | None = None


def normalize_provider(provider: str) -> str:
    """Resolve short provider aliases into the supported backend id."""
    normalized = PROVIDER_ALIASES.get(provider.strip().lower())
    if not normalized:
        supported = ", ".join(sorted(PROVIDER_ALIASES))
        raise ValueError(f"Unsupported provider '{provider}'. Use one of: {supported}")
    return normalized


def build_daily_dialogue_prompts(
    report: DailyReport,
    *,
    recent_reports: list[DailyReport] | None = None,
) -> tuple[str, str, HostPair]:
    """Build the shared system/user prompt pair for daily script generation."""
    source_text = build_daily_dialogue_source_text(report)
    item_count = _count_numbered_items(source_text)
    budget = _dialogue_budget(item_count)
    turn_budget, total_char_floor, total_char_limit = budget[0], budget[1], budget[2]
    deep_story_range, deep_story_turns, lighter_story_turns = budget[3], budget[4], budget[5]

    rng = date_seeded_rng(report.date)
    host_pair = resolve_report_host_pair(report)

    # Evening edition: casual tone for tabloid/lifestyle sources (Ilta-Sanomat)
    if report.edition == "evening":
        edition_style = (
            "\n## 晚间版风格\n"
            "这是晚间版，素材来自 Ilta-Sanomat（芬兰最大的大众媒体），"
            "话题偏生活、消费、社会趣闻、天气和本地民生。\n"
            "- 语气像下班后两个朋友聊今天看到的新鲜事，比早间版更轻松\n"
            "- 生活类话题可以多一句个人感受或联想"
            "（\u201c这价格涨得也太快了\u201d\u201c住西边的人有福了\u201d）\n"
            "- 趣闻和人情味故事可以放慢节奏，多聊两句细节\n"
            "- 硬新闻（政策、安全）仍然简洁客观，不因晚间版就变轻浮\n"
            "- 整体像「晚间散步时的新闻聊天」，不是严肃播报，也不是综艺节目\n"
        )
    else:
        edition_style = ""

    from newsbot.glossary import filter_glossary_cities, format_glossary_for_audio, load_glossary

    glossary = filter_glossary_cities(load_glossary(report.region), source_text)
    system_prompt = DAILY_DIALOGUE_SYSTEM_PROMPT.format(
        host_guidance=build_host_guidance(host_pair),
        host_output_rule=build_host_output_rule(host_pair),
        deep_story_range=deep_story_range,
        deep_story_turns=deep_story_turns,
        lighter_story_turns=lighter_story_turns,
        turn_budget=turn_budget,
        per_turn_limit=170,
        total_char_floor=total_char_floor,
        total_char_limit=total_char_limit,
    ) + edition_style + format_glossary_for_audio(glossary)
    include_promo = should_include_promo(report.date, report.edition)
    if include_promo:
        logger.info(
            "Daily script: including listener sharing promotion for %s/%s",
            report.date,
            report.edition,
        )
        promo_hint = get_promo_hint(report.date, report.edition)
        system_prompt += (
            "\n## 本期推广（自然融入收尾）\n"
            "在收尾的最后几轮中，其中一位主持人用自己的话自然带出这个意思：\n"
            f"「{promo_hint}」\n"
            "- 语气随意、真诚，像朋友之间的推荐，不像广告\n"
            "- 一两句就好，不要展开，不要打断收尾节奏\n"
            '- 不要说\u201c关注\u201d\u201c订阅\u201d\u201c点赞\u201d这类平台术语\n'
            "- 另一位主持人可以简短附和，也可以不接话\n"
        )
    days = ["一", "二", "三", "四", "五", "六", "日"]
    weekday_hint = f"，星期{days[report.date.weekday()]}"
    opener = rng.choice(list(host_pair.host_names))
    calendar_context = get_calendar_context(report.date)
    calendar_context_line = f"- {calendar_context}\n" if calendar_context else ""
    recent_context_block = _build_recent_context_block(report, recent_reports or [])
    if report.edition == "evening":
        opening_line = (
            f"大家好，今天是{report.date.isoformat()}{weekday_hint}，"
            "欢迎来到此刻晚间版，一起聊聊今天芬兰有什么新鲜事。"
        )
    else:
        opening_line = (
            f"大家好，今天是{report.date.isoformat()}{weekday_hint}，"
            "欢迎来到此刻，我们一起看看今天的世界与生活。"
        )
    user_prompt = DAILY_DIALOGUE_USER_PROMPT.format(
        opening_line=opening_line,
        opener=opener,
        calendar_context_line=calendar_context_line,
        source_text=source_text,
        recent_context_block=recent_context_block,
    )
    return system_prompt, user_prompt, host_pair


def build_daily_dialogue_source_text(report: DailyReport) -> str:
    """Build a stricter, source-backed script input from stored report data."""
    if report.categories_json:
        try:
            categories = json.loads(report.categories_json)
        except json.JSONDecodeError:
            logger.warning("Invalid categories_json on report %s, falling back", report.date)
        else:
            factual_source = _build_source_text_from_categories(categories)
            if factual_source:
                return factual_source

    return normalize_audio_brief_text(report)


def _build_recent_context_block(report: DailyReport, recent_reports: list[DailyReport]) -> str:
    window_reports = _recent_reports_in_window(report, recent_reports)
    if not window_reports:
        return (
            f"近{settings.daily_script_recent_context_days}日背景（可选参考）：\n"
            "- 没有可用的前几日报告，可忽略这一节。"
        )

    lines = [
        f"近{settings.daily_script_recent_context_days}日背景（可选参考）：",
        "- 这些内容只是帮助你判断今天的新闻是否和前几天形成延续、对照或回响。",
        "- 完全可以不用；只有在能让今天的脚本更自然、更有信息密度时才引用。",
        "- 如果引用，必须说清楚这是前几天或具体哪一天的事，不要说得像今天刚发生。",
        "- 最多借用 1-2 处，不要把节目写成周回顾。",
    ]
    for past_report in window_reports:
        lines.append(f"{past_report.date.isoformat()}：")
        lines.extend(_build_recent_report_lines(past_report))
    return "\n".join(lines)


def _recent_reports_in_window(
    report: DailyReport,
    recent_reports: list[DailyReport],
) -> list[DailyReport]:
    cutoff = report.date - timedelta(days=settings.daily_script_recent_context_days)
    filtered = [past for past in recent_reports if cutoff <= past.date < report.date]
    return sorted(filtered, key=lambda item: item.date)


def _build_recent_report_lines(report: DailyReport) -> list[str]:
    if report.categories_json:
        try:
            categories = json.loads(report.categories_json)
        except json.JSONDecodeError:
            logger.warning("Invalid categories_json on prior report %s, skipping", report.date)
        else:
            items = _recent_context_items_from_categories(categories)
            if items:
                return items

    fallback = normalize_audio_brief_text(report)
    snippets = re.findall(r"\d+\.\s*(.+)", fallback)
    trimmed = snippets[: settings.daily_script_recent_context_items_per_day]
    return [f"- {snippet.strip()}" for snippet in trimmed if snippet.strip()]


def _recent_context_items_from_categories(categories: dict) -> list[str]:
    articles = categories.get("articles", [])
    if not isinstance(articles, list):
        return []

    items: list[str] = []
    for article in articles[: settings.daily_script_recent_context_items_per_day]:
        if not isinstance(article, dict):
            continue
        title = _clean_source_text(
            str(article.get("title_zh") or article.get("title") or "")
        ).strip()
        summary = _clean_source_text(str(article.get("summary_zh") or "")).strip()
        category = _clean_source_text(str(article.get("category") or "")).strip()
        if not title:
            continue
        parts = [title]
        if summary:
            parts.append(summary)
        if category:
            parts.append(f"类别：{category}")
        items.append(f"- {' '.join(parts)}")
    return items


def generate_daily_dialogue(
    report: DailyReport,
    *,
    recent_reports: list[DailyReport] | None = None,
    provider: str | None = None,
    model: str | None = None,
) -> DailyDialogueResult:
    """Generate one daily dialogue script from a chosen LLM provider."""
    resolved_provider = normalize_provider(provider or settings.daily_script_provider)
    system_prompt, user_prompt, host_pair = build_daily_dialogue_prompts(
        report,
        recent_reports=recent_reports,
    )

    if resolved_provider == "openai":
        model_name = model or settings.daily_script_openai_model
        raw, input_tokens, output_tokens, elapsed = _generate_with_openai(
            model_name,
            system_prompt,
            user_prompt,
        )
    else:
        model_name = model or settings.daily_script_anthropic_model
        raw, input_tokens, output_tokens, elapsed = _generate_with_anthropic(
            model_name,
            system_prompt,
            user_prompt,
        )

    dialogue = _parse_dialogue(raw)
    dialogue = _validate_dialogue(dialogue, host_pair)
    from newsbot.glossary import load_glossary, normalize_audio_text

    glossary = load_glossary(report.region)
    dialogue = [
        {
            "host": turn["host"],
            "text": normalize_audio_text(turn["text"], glossary),
        }
        for turn in dialogue
    ]
    logger.info(
        "Daily script ready via %s/%s: %d turns, %d chars",
        resolved_provider,
        model_name,
        len(dialogue),
        sum(len(turn["text"]) for turn in dialogue),
    )
    return DailyDialogueResult(
        provider=resolved_provider,
        model=model_name,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        host_pair_id=host_pair.pair_id,
        host_names=host_pair.host_names,
        dialogue=dialogue,
        elapsed=elapsed,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def benchmark_daily_dialogue(
    report: DailyReport,
    *,
    recent_reports: list[DailyReport] | None = None,
    providers: list[str],
    output_dir: Path,
) -> list[DailyDialogueResult]:
    """Generate and persist comparable script outputs for multiple vendors."""
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[DailyDialogueResult] = []
    for provider in providers:
        result = generate_daily_dialogue(
            report,
            recent_reports=recent_reports,
            provider=provider,
        )
        save_daily_dialogue_artifacts(result, output_dir / normalize_provider(provider))
        results.append(result)
    return results


def dialogue_to_nlp_texts(dialogue: list[dict], host_pair: HostPair) -> list[dict]:
    """Map host-labelled turns to the ByteDance action=3 `nlp_texts` payload."""
    missing = host_pair.missing_voice_names()
    if missing:
        joined = ", ".join(missing)
        raise RuntimeError(
            "Backup daily host voices are not configured for: "
            f"{joined}. Set NEWSBOT_DAILY_BACKUP_HOST_DAWEI_VOICE and "
            "NEWSBOT_DAILY_BACKUP_HOST_ZHIYUAN_VOICE."
        )
    voice_map = host_pair.voice_map()
    return [
        {
            "speaker": voice_map[turn["host"]],
            "text": turn["text"],
        }
        for turn in dialogue
    ]


def render_dialogue_text(dialogue: list[dict]) -> str:
    """Render a human-readable transcript from the JSON dialogue."""
    return "\n\n".join(f"[{turn['host']}] {turn['text']}" for turn in dialogue)


def save_daily_dialogue_artifacts(
    result: DailyDialogueResult,
    output_base: Path,
    artifacts_dir: Path | None = None,
) -> dict[str, Path]:
    """Write script, prompt, and metadata files for later review."""
    output_base.parent.mkdir(parents=True, exist_ok=True)

    json_path = Path(f"{output_base}.script.json")
    text_path = Path(f"{output_base}.script.txt")
    meta_path = Path(f"{output_base}.script.meta.json")

    # Prompt log goes to artifacts/prompts/ (private, not deployed)
    prompts_dir = (
        artifacts_dir / "prompts" if artifacts_dir else output_base.parents[2] / "prompts"
    )
    prompts_dir.mkdir(parents=True, exist_ok=True)
    prompt_path = prompts_dir / f"{output_base.name}.script.prompt.txt"
    prompt_path.write_text(
        f"[system]\n{result.system_prompt}\n\n[user]\n{result.user_prompt}\n",
        encoding="utf-8",
    )

    json_path.write_text(
        json.dumps(result.dialogue, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    text_path.write_text(render_dialogue_text(result.dialogue), encoding="utf-8")
    meta_path.write_text(
        json.dumps(
            {
                "provider": result.provider,
                "model": result.model,
                "host_pair_id": result.host_pair_id,
                "hosts": list(result.host_names),
                "elapsed_seconds": round(result.elapsed, 3),
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
                "turn_count": len(result.dialogue),
                "total_chars": sum(len(turn["text"]) for turn in result.dialogue),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return {
        "json": json_path,
        "text": text_path,
        "meta": meta_path,
    }


def _count_numbered_items(source_text: str) -> int:
    count = len(re.findall(r"^\d+\.\s", source_text, flags=re.MULTILINE))
    return count or 1


def _build_source_text_from_categories(categories: dict) -> str:
    # Use curated "articles" key (selected above score threshold)
    articles: list[dict] = []
    if "articles" in categories and isinstance(categories["articles"], list):
        articles = [a for a in categories["articles"] if isinstance(a, dict)]
    else:
        for items in categories.values():
            if isinstance(items, list):
                for article in items:
                    if isinstance(article, dict):
                        articles.append(article)

    lines: list[str] = []
    for index, article in enumerate(articles, 1):
        title = _clean_source_text(
            str(article.get("title_zh") or article.get("title") or "")
        ).strip()
        summary = _clean_source_text(str(article.get("summary_zh") or "")).strip()
        category = _clean_source_text(str(article.get("category") or "")).strip()

        if not title and not summary:
            continue

        body_parts = []
        if title:
            body_parts.append(f"标题：{title}。")
        if summary:
            body_parts.append(f"事实摘要：{summary}")
        if category:
            body_parts.append(f"类别：{category}。")

        lines.append(f"{index}. {' '.join(body_parts)}")

    return "\n\n".join(lines)


def _clean_source_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\[(.+?)\]\(.+?\)", r"\1", text)
    text = re.sub(r"\[\d+\]", "", text)
    return text


def _dialogue_budget(item_count: int) -> tuple[str, int, int, str, str, str]:
    # ~250 chars/min spoken Chinese → target 5-7 min = 1250-1750 chars
    # TTS overhead (pauses, pacing) adds ~30%, so raw text targets are higher
    #                    turns    floor  ceil  deep   deep-turns lighter
    if item_count <= 3:
        return "22-28", 2400, 3400, "1-2", "5-6", "3-4"
    if item_count <= 6:
        return "30-38", 3200, 4200, "2-3", "5-6", "2-3"
    return "34-42", 3600, 4800, "2-3", "5-6", "2-3"


def _generate_with_openai(
    model: str,
    system_prompt: str,
    user_prompt: str,
) -> tuple[str, int | None, int | None, float]:
    if not settings.openai_api_key:
        raise RuntimeError("Daily OpenAI script generation requires NEWSBOT_OPENAI_API_KEY")

    client = openai.OpenAI(api_key=settings.openai_api_key)
    start = time.time()
    response = client.chat.completions.create(
        model=model,
        temperature=settings.daily_script_temperature,
        max_tokens=4096,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    elapsed = time.time() - start
    usage = response.usage
    logger.info(
        "OpenAI %s responded in %.1fs (input=%s, output=%s)",
        model,
        elapsed,
        getattr(usage, "prompt_tokens", None),
        getattr(usage, "completion_tokens", None),
    )
    return (
        response.choices[0].message.content or "",
        getattr(usage, "prompt_tokens", None),
        getattr(usage, "completion_tokens", None),
        elapsed,
    )


def _generate_with_anthropic(
    model: str,
    system_prompt: str,
    user_prompt: str,
) -> tuple[str, int | None, int | None, float]:
    if not settings.anthropic_api_key:
        raise RuntimeError("Daily Claude script generation requires NEWSBOT_ANTHROPIC_API_KEY")

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    start = time.time()
    message = _call_with_retry(
        operation_name=f"Anthropic {model} daily script",
        operation=lambda: client.messages.create(
            model=model,
            max_tokens=4096,
            temperature=settings.daily_script_temperature,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        ),
        should_retry=_is_retryable_anthropic_error,
        policy=ANTHROPIC_SCRIPT_RETRY_POLICY,
    )
    elapsed = time.time() - start
    usage = message.usage
    logger.info(
        "Anthropic %s responded in %.1fs (input=%s, output=%s)",
        model,
        elapsed,
        getattr(usage, "input_tokens", None),
        getattr(usage, "output_tokens", None),
    )
    raw = "".join(getattr(block, "text", "") for block in message.content)
    return (
        raw,
        getattr(usage, "input_tokens", None),
        getattr(usage, "output_tokens", None),
        elapsed,
    )


def _call_with_retry(
    *,
    operation_name: str,
    operation: Callable[[], T],
    should_retry: Callable[[Exception], bool],
    policy: RetryPolicy,
) -> T:
    """Run an operation with bounded backoff for retryable failures."""
    for attempt in range(1, policy.max_attempts + 1):
        try:
            return operation()
        except Exception as exc:
            should_try_again = attempt < policy.max_attempts and should_retry(exc)
            if not should_try_again:
                raise

            delay_seconds = policy.delays_seconds[attempt - 1]
            logger.warning(
                "%s failed with retryable error on attempt %d/%d: %s. Retrying in %ds",
                operation_name,
                attempt,
                policy.max_attempts,
                exc,
                delay_seconds,
            )
            time.sleep(delay_seconds)

    raise RuntimeError(f"{operation_name} exhausted retries without returning")


def _is_retryable_anthropic_error(exc: Exception) -> bool:
    """Return True for transient Anthropic failures worth retrying."""
    if isinstance(exc, (anthropic.APIConnectionError, anthropic.APITimeoutError)):
        return True
    if isinstance(exc, anthropic.APIStatusError):
        return exc.response.status_code in ANTHROPIC_TRANSIENT_STATUS_CODES
    return False


def _parse_dialogue(raw: str) -> list[dict]:
    payload = raw.strip()
    if payload.startswith("```"):
        payload = payload.split("\n", 1)[1] if "\n" in payload else payload[3:]
        if payload.endswith("```"):
            payload = payload[:-3].strip()

    start = payload.find("[")
    end = payload.rfind("]")
    if start != -1 and end != -1 and start < end:
        payload = payload[start : end + 1]

    dialogue = json.loads(payload)
    if not isinstance(dialogue, list):
        raise ValueError(f"Expected JSON array, got {type(dialogue).__name__}")
    return dialogue


def _validate_dialogue(dialogue: list[dict], host_pair: HostPair) -> list[dict]:
    cleaned: list[dict] = []
    allowed_hosts = set(host_pair.host_names)
    for index, turn in enumerate(dialogue):
        if not isinstance(turn, dict):
            raise ValueError(f"Turn {index} is not an object: {turn!r}")

        host = str(turn.get("host", "")).strip()
        text = re.sub(r"\s+", " ", str(turn.get("text", ""))).strip()
        if host not in allowed_hosts:
            raise ValueError(
                "Turn "
                f"{index} has unknown host '{host}', expected one of "
                f"{sorted(allowed_hosts)}"
            )
        if not text:
            raise ValueError(f"Turn {index} has empty text")
        if len(text) > 180:
            logger.warning("Truncating overlong daily turn %d from %d chars", index, len(text))
            text = text[:177].rstrip() + "..."
        cleaned.append({"host": host, "text": text})

    if len(cleaned) < 4:
        raise ValueError("Daily dialogue is too short to be usable")
    return _polish_closing_turns(cleaned)


def _polish_closing_turns(dialogue: list[dict]) -> list[dict]:
    """Remove weak filler openers from the final turns to avoid awkward TTS starts."""
    start = max(0, len(dialogue) - 2)
    for index in range(start, len(dialogue)):
        text = dialogue[index]["text"]
        polished = WEAK_CLOSING_OPENER_RE.sub("", text, count=1).strip()
        if polished and polished != text:
            logger.info(
                "Stripping weak closing-turn opener from daily turn %d: %r",
                index + 1,
                text[:24],
            )
            dialogue[index] = {**dialogue[index], "text": polished}
    return dialogue
