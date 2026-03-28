"""Daily run trace sidecars for human review."""

from __future__ import annotations

import json
import os
import traceback
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from newsbot.config import settings
from newsbot.generate.templates import get_template_env


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.isoformat()


def _duration_seconds(started_at: datetime | None, finished_at: datetime | None) -> float | None:
    if started_at is None or finished_at is None:
        return None
    return round((finished_at - started_at).total_seconds(), 3)


def _status_label(status: str) -> str:
    mapping = {
        "pending": "待运行",
        "running": "运行中",
        "succeeded": "成功",
        "failed": "失败",
        "skipped": "跳过",
        "no_report": "无日报",
    }
    return mapping.get(status, status)


def _stringify(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.3f}".rstrip("0").rstrip(".")
    return str(value)


def _format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    if seconds < 1:
        return f"{int(seconds * 1000)} ms"
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes = int(seconds // 60)
    remaining = seconds - (minutes * 60)
    return f"{minutes}m {remaining:.1f}s"


def _human_bytes(size: int | None) -> str:
    if size is None:
        return "—"
    units = ["B", "KB", "MB", "GB"]
    value = float(size)
    unit = units[0]
    for candidate in units:
        unit = candidate
        if value < 1024 or candidate == units[-1]:
            break
        value /= 1024
    if unit == "B":
        return f"{int(value)} {unit}"
    return f"{value:.1f} {unit}"


def _github_run_url() -> str:
    server = os.environ.get("GITHUB_SERVER_URL", "").rstrip("/")
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    if not server or not repo or not run_id:
        return ""
    return f"{server}/{repo}/actions/runs/{run_id}"


@dataclass
class TraceObservation:
    label: str
    value: str


@dataclass
class TraceArtifact:
    label: str
    href: str
    description: str = ""


@dataclass
class TraceStage:
    key: str
    label: str
    status: str = "pending"
    summary: str = ""
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = None
    observations: list[TraceObservation] = field(default_factory=list)
    artifacts: list[TraceArtifact] = field(default_factory=list)
    error: str = ""

    @property
    def status_label(self) -> str:
        return _status_label(self.status)

    @property
    def duration_label(self) -> str:
        return _format_duration(self.duration_seconds)


@dataclass
class DailyRunTrace:
    region: str
    report_date: str
    status: str = "running"
    summary: str = ""
    started_at: datetime = field(default_factory=_now_utc)
    finished_at: datetime | None = None
    github_run_url: str = field(default_factory=_github_run_url)
    github_sha: str = field(default_factory=lambda: os.environ.get("GITHUB_SHA", "").strip())
    github_event_name: str = field(
        default_factory=lambda: os.environ.get("GITHUB_EVENT_NAME", "").strip()
    )
    stages: list[TraceStage] = field(default_factory=list)
    artifacts: list[TraceArtifact] = field(default_factory=list)

    @classmethod
    def for_daily_run(cls, region: str, report_date: date) -> "DailyRunTrace":
        stage_defs = (
            ("collect", "收集"),
            ("analyze", "分析"),
            ("generate", "生成"),
            ("audio", "音频"),
            ("publish", "发布"),
            ("email", "邮件"),
            ("wechat", "微信"),
            ("group_message", "群消息"),
            ("cleanup", "清理"),
        )
        return cls(
            region=region,
            report_date=report_date.isoformat(),
            stages=[TraceStage(key=key, label=label) for key, label in stage_defs],
        )

    @property
    def status_label(self) -> str:
        return _status_label(self.status)

    @property
    def duration_seconds(self) -> float | None:
        return _duration_seconds(self.started_at, self.finished_at)

    @property
    def duration_label(self) -> str:
        return _format_duration(self.duration_seconds)

    @property
    def stem(self) -> str:
        base = self.report_date
        if self.region.endswith("-evening"):
            return f"{base}-evening"
        return base

    @property
    def report_href(self) -> str:
        return f"{self.stem}.html"

    @property
    def audio_href(self) -> str:
        return f"{self.stem}.mp3"

    @property
    def trace_html_href(self) -> str:
        return f"{self.stem}.trace.html"

    @property
    def trace_json_href(self) -> str:
        return f"{self.stem}.trace.json"

    @property
    def trace_md_href(self) -> str:
        return f"{self.stem}.trace.md"

    @property
    def public_report_url(self) -> str:
        return f"{settings.base_url}/reports/{self.report_href}"

    @property
    def public_trace_url(self) -> str:
        return f"{settings.base_url}/reports/{self.trace_html_href}"

    @property
    def public_audio_url(self) -> str:
        return f"{settings.base_url}/reports/{self.audio_href}"

    def _stage(self, key: str) -> TraceStage:
        for stage in self.stages:
            if stage.key == key:
                return stage
        raise KeyError(f"Unknown trace stage: {key}")

    def start_stage(self, key: str) -> None:
        stage = self._stage(key)
        stage.status = "running"
        stage.started_at = _now_utc()
        stage.finished_at = None
        stage.duration_seconds = None
        stage.summary = ""
        stage.error = ""
        stage.observations = []
        stage.artifacts = []

    def finish_stage(
        self,
        key: str,
        *,
        status: str = "succeeded",
        summary: str = "",
        observations: dict[str, object] | None = None,
        artifacts: list[tuple[str, str, str]] | None = None,
        error: str = "",
    ) -> None:
        stage = self._stage(key)
        if stage.started_at is None:
            stage.started_at = _now_utc()
        stage.finished_at = _now_utc()
        stage.duration_seconds = _duration_seconds(stage.started_at, stage.finished_at)
        stage.status = status
        stage.summary = summary
        stage.error = error
        if observations is not None:
            stage.observations = [
                TraceObservation(label=label, value=_stringify(value))
                for label, value in observations.items()
            ]
        if artifacts is not None:
            stage.artifacts = [
                TraceArtifact(label=label, href=href, description=description)
                for label, href, description in artifacts
            ]

    def skip_remaining(self, after_key: str, *, reason: str) -> None:
        started_skipping = False
        for stage in self.stages:
            if stage.key == after_key:
                started_skipping = True
                continue
            if not started_skipping or stage.status != "pending":
                continue
            stage.status = "skipped"
            stage.summary = reason

    def finalize(self, *, status: str, summary: str = "") -> None:
        self.status = status
        self.summary = summary
        self.finished_at = _now_utc()

    def add_artifacts(self, artifacts: list[tuple[str, str, str]]) -> None:
        self.artifacts = [
            TraceArtifact(label=label, href=href, description=description)
            for label, href, description in artifacts
        ]

    def fail_run(self, stage_key: str, exc: Exception) -> None:
        error = f"{type(exc).__name__}: {exc}"
        stage = self._stage(stage_key)
        if stage.status == "running":
            self.finish_stage(
                stage_key,
                status="failed",
                summary="阶段失败，运行中断。",
                observations={"异常": error},
                error=traceback.format_exc(limit=20),
            )
        elif stage.status == "pending":
            self.finish_stage(
                stage_key,
                status="failed",
                summary="阶段尚未开始即失败。",
                observations={"异常": error},
                error=traceback.format_exc(limit=20),
            )
        self.skip_remaining(stage_key, reason="前一阶段失败，未运行。")
        self.finalize(status="failed", summary=error)

    def to_payload(self) -> dict:
        payload = asdict(self)
        payload["started_at"] = _iso(self.started_at)
        payload["finished_at"] = _iso(self.finished_at)
        payload["duration_seconds"] = self.duration_seconds
        payload["duration_label"] = self.duration_label
        payload["status_label"] = self.status_label
        payload["public_report_url"] = self.public_report_url
        payload["public_audio_url"] = self.public_audio_url
        payload["public_trace_url"] = self.public_trace_url
        payload["report_href"] = self.report_href
        payload["audio_href"] = self.audio_href
        payload["trace_html_href"] = self.trace_html_href
        payload["trace_json_href"] = self.trace_json_href
        payload["trace_md_href"] = self.trace_md_href
        payload["has_report_artifact"] = any(
            artifact.label == "日报页面" for artifact in self.artifacts
        )
        for stage in payload["stages"]:
            stage["started_at"] = _iso(stage["started_at"])
            stage["finished_at"] = _iso(stage["finished_at"])
            stage["duration_label"] = _format_duration(stage["duration_seconds"])
            stage["status_label"] = _status_label(stage["status"])
        return payload

    def write(self, output_dir: Path) -> dict[str, Path]:
        reports_dir = output_dir / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        json_path = reports_dir / self.trace_json_href
        html_path = reports_dir / self.trace_html_href
        md_path = reports_dir / self.trace_md_href

        payload = self.to_payload()
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(render_trace_markdown(payload), encoding="utf-8")

        env = get_template_env()
        template = env.get_template("report_trace.html.j2")
        html_path.write_text(
            template.render(trace=payload),
            encoding="utf-8",
        )
        return {"json": json_path, "html": html_path, "md": md_path}


def render_trace_markdown(trace: dict) -> str:
    lines = [
        f"## 每日运行记录 {trace['report_date']}",
        "",
        f"- 状态：{trace['status_label']}",
        f"- 地区：{trace['region']}",
        f"- 总耗时：{trace['duration_label']}",
    ]
    if trace.get("github_run_url"):
        lines.append(f"- GitHub Actions：{trace['github_run_url']}")
    if trace.get("github_sha"):
        lines.append(f"- 提交：`{trace['github_sha'][:7]}`")
    lines.append(f"- 公开运行页：{trace['public_trace_url']}")
    if trace["status"] == "succeeded":
        lines.append(f"- 日报页面：{trace['public_report_url']}")
        lines.append(f"- 音频：{trace['public_audio_url']}")
    lines.append("")
    if trace.get("summary"):
        lines.append(trace["summary"])
        lines.append("")

    lines.extend(
        [
            "| 阶段 | 状态 | 用时 | 摘要 |",
            "|---|---|---:|---|",
        ]
    )
    for stage in trace["stages"]:
        lines.append(
            f"| {stage['label']} | {stage['status_label']} | {stage['duration_label']} | "
            f"{stage.get('summary') or '—'} |"
        )
    lines.append("")

    for stage in trace["stages"]:
        if not stage.get("observations") and not stage.get("artifacts") and not stage.get("error"):
            continue
        lines.append(f"### {stage['label']}")
        if stage.get("summary"):
            lines.append(stage["summary"])
        for observation in stage.get("observations", []):
            lines.append(f"- {observation['label']}：{observation['value']}")
        for artifact in stage.get("artifacts", []):
            detail = f" ({artifact['description']})" if artifact.get("description") else ""
            lines.append(f"- {artifact['label']}：`{artifact['href']}`{detail}")
        if stage.get("error"):
            lines.append("")
            lines.append("```text")
            lines.append(stage["error"].rstrip())
            lines.append("```")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def load_script_trace_observations(
    artifacts_dir: Path,
    report_date: date,
    *,
    stem_override: str | None = None,
) -> tuple[dict[str, object], list[tuple[str, str, str]]]:
    """Load saved script metadata and public artifact links for the audio stage."""
    stem = stem_override or report_date.isoformat()
    reports_dir = artifacts_dir / "reports"
    meta_path = reports_dir / f"{stem}.script.meta.json"
    observations: dict[str, object] = {}
    artifacts: list[tuple[str, str, str]] = []

    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
        observations.update(
            {
                "脚本提供商": meta.get("provider") or "—",
                "脚本模型": meta.get("model") or "—",
                "脚本回合数": meta.get("turn_count") or "—",
                "脚本总字数": meta.get("total_chars") or "—",
                "主持组合": " · ".join(meta.get("hosts") or []),
            }
        )

    for label, suffix, description in (
        ("脚本文本", ".script.txt", "便于人工快速审阅"),
        ("脚本 JSON", ".script.json", "TTS 输入结构"),
        ("脚本元数据", ".script.meta.json", "模型、耗时、字数统计"),
    ):
        artifact_path = reports_dir / f"{stem}{suffix}"
        if artifact_path.exists():
            artifacts.append((label, artifact_path.name, description))

    return observations, artifacts


def build_public_artifacts(
    trace: DailyRunTrace,
    report_exists: bool,
    audio_exists: bool,
) -> list[tuple[str, str, str]]:
    """Return top-level public artifact links for the trace page."""
    artifacts = [
        ("运行 JSON", trace.trace_json_href, "结构化侧边文件"),
    ]
    if report_exists:
        artifacts.append(("日报页面", trace.report_href, "公开中文日报"))
    if audio_exists:
        artifacts.append(("日报音频", trace.audio_href, "公开音频文件"))
    if trace.github_run_url:
        artifacts.append(("GitHub Actions", trace.github_run_url, "触发这次运行的工作流"))
    return artifacts
