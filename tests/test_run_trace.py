import json
from datetime import date

from newsbot.run_trace import (
    DailyRunTrace,
    build_public_artifacts,
    load_script_trace_observations,
)


def test_daily_run_trace_writes_json_markdown_and_html(tmp_path):
    output_dir = tmp_path / "output"
    reports_dir = output_dir / "reports"
    reports_dir.mkdir(parents=True)
    (reports_dir / "2026-03-22.html").write_text("<html>report</html>", encoding="utf-8")
    (reports_dir / "2026-03-22.mp3").write_bytes(b"mp3")

    trace = DailyRunTrace.for_daily_run("finland", date(2026, 3, 22))
    trace.start_stage("collect")
    trace.finish_stage(
        "collect",
        summary="RSS 抓取完成。",
        observations={"新增文章": 4, "来源数": 2},
    )
    trace.finalize(status="succeeded", summary="日报、音频与运行记录已生成。")
    trace.add_artifacts(build_public_artifacts(trace, report_exists=True, audio_exists=True))

    paths = trace.write(output_dir)

    payload = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert payload["status"] == "succeeded"
    assert payload["stages"][0]["summary"] == "RSS 抓取完成。"
    assert "日报页面" in paths["html"].read_text(encoding="utf-8")
    assert "每日运行记录 2026-03-22" in paths["md"].read_text(encoding="utf-8")


def test_load_script_trace_observations_reads_saved_sidecars(tmp_path):
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir(parents=True)
    reports_dir.joinpath("2026-03-22.script.meta.json").write_text(
        json.dumps(
            {
                "provider": "openai",
                "model": "gpt-4o",
                "turn_count": 8,
                "total_chars": 1234,
                "hosts": ["大一", "苏苏"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    for suffix in (".script.txt", ".script.json", ".script.prompt.txt"):
        reports_dir.joinpath(f"2026-03-22{suffix}").write_text("x", encoding="utf-8")

    observations, artifacts = load_script_trace_observations(tmp_path, date(2026, 3, 22))

    assert (reports_dir / "2026-03-22.script.prompt.txt").exists()
    assert observations["脚本提供商"] == "openai"
    assert observations["脚本模型"] == "gpt-4o"
    assert observations["主持组合"] == "大一 · 苏苏"
    assert [artifact[0] for artifact in artifacts] == [
        "脚本文本",
        "脚本 JSON",
        "脚本元数据",
    ]
