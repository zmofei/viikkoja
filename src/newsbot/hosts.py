"""Canonical host personas and prompt renderers for audio scripts."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date

from newsbot.models import DailyReport

# ── Evening hosts (大一 · 苏苏)
VOICE_MIZAI = "zh_female_mizaitongxue_v2_saturn_bigtts"
VOICE_DAYI = "zh_male_dayixiansheng_v2_saturn_bigtts"

# ── Morning hosts (大伟 · 志远)
VOICE_DAWEI = "zh_male_liufei_v2_saturn_bigtts"
VOICE_ZHIYUAN = "zh_male_xiaolei_v2_saturn_bigtts"

PAIR_ALIASES = {
    "primary": "evening",
    "backup": "morning",
}


@dataclass(frozen=True)
class HostProfile:
    host_id: str
    name: str
    gender: str
    voice_id: str
    identity: str
    background: tuple[str, ...]
    role: str
    speaking_traits: tuple[str, ...]
    avoid: tuple[str, ...]


@dataclass(frozen=True)
class HostPair:
    pair_id: str
    hosts: tuple[HostProfile, HostProfile]
    relationship: tuple[str, ...]

    @property
    def host_names(self) -> tuple[str, str]:
        return tuple(host.name for host in self.hosts)

    @property
    def display_label(self) -> str:
        return " · ".join(self.host_names)

    @property
    def voice_ids(self) -> tuple[str, str]:
        return tuple(host.voice_id for host in self.hosts)

    def voice_map(self) -> dict[str, str]:
        return {host.name: host.voice_id for host in self.hosts}

    def missing_voice_names(self) -> list[str]:
        return [host.name for host in self.hosts if not host.voice_id.strip()]


def _stable_unit_float(key: str) -> float:
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / float(1 << 64)



def build_host_pairs() -> dict[str, HostPair]:
    """Return the supported audio host pairs from the canonical registry."""
    evening = HostPair(
        pair_id="evening",
        hosts=(
            HostProfile(
                host_id="dayi",
                name="大一",
                gender="男",
                voice_id=VOICE_DAYI,
                identity="中文内容编辑和音频制作人，在芬兰生活7年",
                background=(
                    "长期整理本地新闻、政策和公共信息，习惯先核事实，再讲重点。",
                ),
                role="编辑台锚点，负责收拢主线、确认事实边界、把节奏稳住",
                speaking_traits=(
                    "语言简练，不卖弄专业",
                    "擅长把复杂信息压成清楚的一条线",
                    "做判断时克制，优先讲清事实和影响",
                ),
                avoid=(
                    "不要像在念社论",
                    "不要频繁下价值判断",
                    "不要用夸张感叹推动气氛",
                ),
            ),
            HostProfile(
                host_id="susu",
                name="苏苏",
                gender="女",
                voice_id=VOICE_MIZAI,
                identity="护理与生活服务从业者，在芬兰生活5年",
                background=(
                    "熟悉医院、老人照护、康复和家庭压力这些日常场景，关注政策落到人身上的真实感受。",
                ),
                role="生活观察者，负责补背景、解释具体影响、把新闻带回真实生活",
                speaking_traits=(
                    "口吻自然清晰，贴近日常",
                    "善于把抽象制度讲到家庭和个人处境",
                    "有同理心，但不煽情",
                ),
                avoid=(
                    "不要只重复上一句",
                    "不要空泛抒情",
                    "不要把每条新闻都讲成情绪故事",
                ),
            ),
        ),
        relationship=(
            "像熟悉的同事，不客套，但也不互损。",
            "大一负责收拢主线和确认事实边界，苏苏负责把影响讲到具体生活里。",
            "谁先开口、谁多说一点、谁来收尾，每期都可以变化。",
        ),
    )
    morning = HostPair(
        pair_id="morning",
        hosts=(
            HostProfile(
                host_id="dawei",
                name="大伟",
                gender="男",
                voice_id=VOICE_DAWEI,
                identity="公共政策分析师，在芬兰定居10年，长期跟踪芬兰政府政策与社会议题",
                background=(
                    "习惯用数据和趋势理解社会变化，能把复杂政策议题拆成\u201c发生了什么、为什么、影响谁\u201d的清晰逻辑链。",
                ),
                role="节目主线，负责梳理事件背景、厘清政策脉络、把节奏稳住",
                speaking_traits=(
                    "语言简练，善用数据和对比推进信息",
                    "把抽象制度翻译成具体影响，不卖弄专业",
                    "冷静克制，做判断时优先讲清事实边界",
                ),
                avoid=(
                    "不要像在念简报或政策摘要",
                    "不要过度技术化，让听众觉得在听报告",
                    "不要频繁下价值判断",
                ),
            ),
            HostProfile(
                host_id="zhiyuan",
                name="志远",
                gender="男",
                voice_id=VOICE_ZHIYUAN,
                identity="在芬兰生活7年，做过移民融入协调和社区翻译，现为自由撰稿人",
                background=(
                    "接触过医疗、福利、就业、教育各类公共系统，深知政策从文件到现实之间的落差，习惯从普通人处境看新闻。",
                ),
                role="生活落地，负责把新闻拉回普通人的日常处境，提出听众心里会有的真实疑问",
                speaking_traits=(
                    "善于把抽象政策翻译成对家庭和个人的实际影响",
                    "关注被统计数字遮住的个体处境",
                    "口吻平实，有温度但不煽情",
                ),
                avoid=(
                    "不要把每条新闻都往移民或社区议题上扯",
                    "不要刻意代表某个群体发言",
                    "不要空泛抒情或说教",
                ),
            ),
        ),
        relationship=(
            "两人是认识多年的老朋友，不用客套，能直接接话也能自然反驳。",
            "大伟负责梳理政策结构和事实脉络，志远负责把影响讲到具体生活里。",
        ),
    )
    return {evening.pair_id: evening, morning.pair_id: morning}


def get_daily_host_pair(pair_id: str) -> HostPair:
    normalized_pair_id = PAIR_ALIASES.get(pair_id.strip().lower(), pair_id.strip().lower())
    pairs = build_host_pairs()
    try:
        return pairs[normalized_pair_id]
    except KeyError as exc:
        supported = ", ".join(sorted([*pairs, *PAIR_ALIASES]))
        raise ValueError(
            f"Unknown daily host pair '{pair_id}'. Expected one of: {supported}"
        ) from exc


def select_daily_host_pair(edition: str) -> HostPair:
    """Select the host pair for a given edition: morning → 大伟·志远, evening → 大一·苏苏."""
    pair_id = "morning" if edition == "morning" else "evening"
    return get_daily_host_pair(pair_id)


PROMO_PROBABILITY = 0.15

# Each entry is a distinct scenario angle fed to the LLM as a concrete hint,
# so the generated promo line starts from a different place each time.
_PROMO_HINTS: tuple[str, ...] = (
    "身边有刚来芬兰、还在适应生活的朋友？可以顺手把节目推给他们，一句话带过就行",
    "发到微信群里——说不定今天有条新闻刚好有人用得上，随口一提",
    "有朋友每天上班路上不知道听什么，这个或许合适，提一句试试",
    "身边芬兰语还不太顺畅、看新闻费劲的朋友，可以推荐一下，就一句",
    "如果觉得今天几条新闻有意思，转给在芬兰的朋友——不用多说，他们能懂",
    "随口提一句\u201c有个节目还不错\u201d就够了，不用像在做推广",
)


def should_include_promo(report_date: date, edition: str = "morning") -> bool:
    """Deterministic 15% chance of including a listener sharing promotion."""
    return _stable_unit_float(f"promo:{report_date.isoformat()}:{edition}") < PROMO_PROBABILITY


def get_promo_hint(report_date: date, edition: str = "morning") -> str:
    """Pick a distinct promo angle deterministically per date+edition."""
    key = f"promo-hint:{report_date.isoformat()}:{edition}"
    idx = int(_stable_unit_float(key) * len(_PROMO_HINTS))
    return _PROMO_HINTS[min(idx, len(_PROMO_HINTS) - 1)]


def serialize_host_pair(pair: HostPair) -> dict[str, str]:
    return {
        "pair_id": pair.pair_id,
        "label": pair.display_label,
    }


def resolve_report_host_pair(report: DailyReport) -> HostPair:
    """Resolve the host pair for a report, preferring persisted report metadata."""
    if report.categories_json:
        try:
            payload = json.loads(report.categories_json)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            audio_hosts = payload.get("audio_hosts")
            if isinstance(audio_hosts, dict):
                pair_id = str(audio_hosts.get("pair_id") or "").strip()
                if pair_id:
                    return get_daily_host_pair(pair_id)
    return select_daily_host_pair(report.edition)


def _render_host_block(host: HostProfile, *, heading: str | None = None) -> list[str]:
    lines: list[str] = []
    if heading:
        lines.append(heading)
    lines.append(f"身份：{host.identity}")
    for item in host.background:
        lines.append(f"背景：{item}")
    lines.append(f"对话职能：{host.role}")
    lines.append("说话特点：")
    for trait in host.speaking_traits:
        lines.append(f"- {trait}")
    lines.append("不要做的事：")
    for item in host.avoid:
        lines.append(f"- {item}")
    return lines


def build_host_guidance(pair: HostPair) -> str:
    """Render host guidance for the short daily audio prompt."""
    sections = ["## 主持人"]
    for host in pair.hosts:
        sections.append(f"- {host.name}（{host.gender}）：{host.identity}")
        if host.background:
            sections.append(
                "  - 背景线索：只在真的有助于解释新闻时，偶尔自然带出一小句，不要专门介绍自己"
            )
            sections.append(f"    - {host.background[0]}")
        sections.append(f"  - 对话职能：{host.role}")
        sections.append("  - 说话特点：")
        for trait in host.speaking_traits:
            sections.append(f"    - {trait}")
        sections.append("  - 不要做的事：")
        for item in host.avoid:
            sections.append(f"    - {item}")
        sections.append("    - 不要反复提醒听众自己的职业或在芬兰住了几年")

    sections.append("")
    sections.append("## 两人关系")
    for item in pair.relationship:
        sections.append(f"- {item}")
    return "\n".join(sections)


def build_research_host_guidance(pair: HostPair) -> str:
    """Render host guidance for longer-form episode prompts."""
    sections = ["## 主持人设定"]
    for host in pair.hosts:
        sections.extend(_render_host_block(host, heading=f"### {host.name}（{host.gender}）"))
        sections.append("")

    sections.append("### 两人关系")
    for item in pair.relationship:
        sections.append(f"- {item}")
    return "\n".join(sections).rstrip()


def build_host_output_rule(pair: HostPair) -> str:
    names = " 或 ".join(f"“{name}”" for name in pair.host_names)
    return f"- host 只能是 {names}"
