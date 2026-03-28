"""Essay podcast script generation via Anthropic (Opus 4.6).

Standalone long-form episode generator: source material + user brief → dual-host script.
"""

import json
import logging
import time
from pathlib import Path

import anthropic

from newsbot.config import settings
from newsbot.hosts import (
    HostPair,
    build_research_host_guidance,
    get_daily_host_pair,
)

logger = logging.getLogger(__name__)

ANTHROPIC_TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 529}

ESSAY_SYSTEM_PROMPT = """\
你是一位专业的中文播客脚本编剧，负责为一档面向华人听众的深度分析播客撰写双人对话脚本。

## 节目定位
这不是新闻简报——这是一档长篇思想交流节目（约15-20分钟）。\
两位主持人围绕一个主题进行真正的讨论，分享观点、引用历史和学术材料、\
提出自己的分析框架，并可以有礼貌但真实的分歧。

{host_guidance}

## 对话风格
- 像两个知识丰富的老友在深聊——有见地、有锋芒、有温度
- 60%观点与分析，40%信息与论据
- 可以引用历史人物、学者观点、具体事件
- 鼓励真正的思想碰撞：一方提出观点，另一方可以质疑、补充或从不同角度回应
- 不要互相恭维或空洞附和
- 适度使用口语化表达，但保持知识分子式的讨论氛围

## 素材使用
- 用户提供的素材和观点是主要参考，但主持人可以延伸讨论
- 忠实传达素材中的核心论点和事实
- 主持人可以加入自己的分析视角和类比
- 历史事件和学术概念可以适度展开
- 不要编造具体数据或虚构事件

## 技术限制
- 每轮对话（text字段）不超过280个字符
- 每轮对话不少于15个字符——过短的轮次会导致TTS语音合成音量和语调异常。\
短问题请附带一句补充，不要只写三五个字的单独轮次
- 目标时长：{target_minutes}分钟（约150字/分钟）
- 总轮次目标：{turn_budget}
- 输出直接送TTS合成，必须适合朗读
- 不念编号、emoji、引用号、markdown

## 脚本结构
1. **开场**（3-4轮）：简短引入本期话题，点出为什么值得聊
2. **主体讨论**：按主题的逻辑线索展开，每个要点3-5轮深入
3. **收尾**（2-3轮）：提炼核心观点，留下思考空间

## 避免模型腔
禁用模板句：
"让我们来关注""值得一提的是""总的来说""与此同时"
"可以看到""接下来我们来看""这一事件引发广泛关注"
不要一方说完观点，另一方马上用近义词重复。
不要加无意义寒暄、感叹或捧哏。

## 输出格式
只输出一个JSON数组，不加解释文字或markdown代码块。
{{"host": "某位主持人名字", "text": "..."}}

{host_output_rule}
- text 必须是可直接朗读的完整句子
"""

ESSAY_USER_PROMPT = """\
请根据以下素材和用户观点，撰写一期「{topic}」的双人深度对话脚本。

## 用户的角度和观点
{brief}

## 参考素材
{sources_text}

要求：
- 围绕用户提供的角度和论点展开讨论
- 充分利用素材中的信息和论据
- 两位主持人可以从不同角度切入，形成有层次的讨论
- 保持知识性和思辨性，避免流于表面
"""


def load_sources(paths: list[Path]) -> str:
    """Read and concatenate source files with separators."""
    parts = []
    for path in paths:
        text = path.read_text(encoding="utf-8").strip()
        if text:
            parts.append(f"--- {path.name} ---\n{text}")
    return "\n\n".join(parts)


def load_brief(brief: str) -> str:
    """Load brief from a file path or return as-is if it's inline text."""
    path = Path(brief)
    if path.exists() and path.is_file():
        return path.read_text(encoding="utf-8").strip()
    return brief


def generate_essay_script(
    topic: str,
    sources_text: str,
    brief: str,
    *,
    model: str = "claude-opus-4-6",
    target_minutes: int = 18,
) -> tuple[list[dict], str, str, float]:
    """Generate a dual-host podcast script from source material and user brief."""
    if not settings.anthropic_api_key:
        raise RuntimeError("Essay script generation requires NEWSBOT_ANTHROPIC_API_KEY")

    host_pair = get_daily_host_pair("backup")
    host_a, host_b = host_pair.host_names

    # ~150 chars/min spoken → 18 min ≈ 2700 chars, ~280 max/turn → ~55-70 turns
    turn_budget = "55-70"

    system_prompt = ESSAY_SYSTEM_PROMPT.format(
        host_guidance=build_research_host_guidance(host_pair),
        target_minutes=target_minutes,
        turn_budget=turn_budget,
        host_output_rule=f'- host 只能是 "{host_a}" 或 "{host_b}"',
    )

    user_prompt = ESSAY_USER_PROMPT.format(
        topic=topic,
        brief=brief,
        sources_text=sources_text,
    )

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    logger.info("Generating essay script via %s...", model)
    start = time.time()
    message = _call_with_retry(client, model, system_prompt, user_prompt)
    elapsed = time.time() - start

    raw = "".join(getattr(block, "text", "") for block in message.content)
    usage = message.usage
    logger.info(
        "%s responded in %.1fs (input=%s, output=%s)",
        model,
        elapsed,
        getattr(usage, "input_tokens", None),
        getattr(usage, "output_tokens", None),
    )

    dialogue = _parse_dialogue(raw)
    dialogue = _validate_dialogue(dialogue, host_pair)

    logger.info(
        "Essay script: %d turns, %d chars",
        len(dialogue),
        sum(len(turn["text"]) for turn in dialogue),
    )

    return dialogue, system_prompt, user_prompt, elapsed


def save_essay_artifacts(
    dialogue: list[dict],
    output_dir: Path,
) -> dict[str, Path]:
    """Write script artifacts to output directory."""
    output_dir.mkdir(parents=True, exist_ok=True)

    json_path = output_dir / "podcast_script.json"
    text_path = output_dir / "podcast_script.txt"

    json_path.write_text(
        json.dumps(dialogue, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    text_path.write_text(
        "\n\n".join(f"[{turn['host']}] {turn['text']}" for turn in dialogue),
        encoding="utf-8",
    )
    return {"json": json_path, "text": text_path}


# ── Internal helpers


def _call_with_retry(
    client: anthropic.Anthropic,
    model: str,
    system_prompt: str,
    user_prompt: str,
    max_retries: int = 3,
) -> anthropic.types.Message:
    delays = (15, 45, 90)
    for attempt in range(1, max_retries + 1):
        try:
            return client.messages.create(
                model=model,
                max_tokens=8192,
                temperature=0.7,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )
        except Exception as exc:
            retryable = _is_retryable(exc)
            if attempt < max_retries and retryable:
                delay = delays[attempt - 1]
                logger.warning(
                    "Attempt %d/%d failed: %s. Retrying in %ds",
                    attempt, max_retries, exc, delay,
                )
                import time as _time

                _time.sleep(delay)
            else:
                raise
    raise RuntimeError("Exhausted retries without returning")


def _is_retryable(exc: Exception) -> bool:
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

    return json.loads(payload)


def _validate_dialogue(dialogue: list[dict], host_pair: HostPair) -> list[dict]:
    allowed = set(host_pair.host_names)
    cleaned = []
    for index, turn in enumerate(dialogue):
        host = str(turn.get("host", "")).strip()
        text = str(turn.get("text", "")).strip()
        if host not in allowed:
            raise ValueError(
                f"Turn {index} has unknown host '{host}', expected {sorted(allowed)}"
            )
        if not text:
            logger.warning("Skipping empty turn %d", index)
            continue
        cleaned.append({"host": host, "text": text})
    if len(cleaned) < 10:
        raise ValueError("Essay dialogue too short to be usable")
    return cleaned
