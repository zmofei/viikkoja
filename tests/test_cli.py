import asyncio as py_asyncio
import json
from datetime import date

import pytest
from click.testing import CliRunner

from newsbot import main as main_module
from newsbot.analyze import scorer as scorer_module
from newsbot.collect import rss as collect_rss_module
from newsbot.distribute import email as email_module
from newsbot.distribute import rss_feed as rss_feed_module
from newsbot.distribute import static_site as static_site_module
from newsbot.distribute import wechat as wechat_module
from newsbot.generate import audio as generated_audio_module
from newsbot.generate import report as report_module
from newsbot.validate import source_links as source_links_module
from tests.factories import make_raw_article, make_region_config


def test_publish_command_rerenders_and_sends_to_override(monkeypatch, tmp_path, sample_report):
    runner = CliRunner()
    output_dir = tmp_path / "output"
    rerendered_report = sample_report.model_copy(
        update={"full_report_html": "<html>rerendered</html>"}
    )
    calls: dict[str, list] = {
        "rerender": [],
        "publish_report": [],
        "publish_index": [],
        "publish_feed": [],
        "send_newsletter": [],
    }

    class FakeDB:
        last_instance = None

        def __init__(self, _path):
            self.get_report_calls = []
            FakeDB.last_instance = self

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get_report(self, region: str, report_date: date):
            self.get_report_calls.append((region, report_date))
            return sample_report

    def fake_rerender_report(db, report):
        calls["rerender"].append((db, report))
        return rerendered_report

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module.settings, "output_dir", output_dir)
    monkeypatch.setattr(report_module, "rerender_report", fake_rerender_report)
    monkeypatch.setattr(
        static_site_module,
        "publish_report",
        lambda report, out: calls["publish_report"].append((report, out)),
    )
    monkeypatch.setattr(
        static_site_module,
        "publish_index",
        lambda out: calls["publish_index"].append(out),
    )
    monkeypatch.setattr(
        rss_feed_module,
        "publish_feed",
        lambda db, region, out: calls["publish_feed"].append((db, region, out)),
    )
    monkeypatch.setattr(
        email_module,
        "send_newsletter",
        lambda report, to_override=None: calls["send_newsletter"].append(
            (report, to_override)
        ) or 1,
    )

    result = runner.invoke(
        main_module.cli,
        [
            "publish",
            "--region",
            "finland",
            "--date",
            "2026-03-10",
            "--rerender",
            "--to",
            "reader@example.com",
        ],
    )

    assert result.exit_code == 0
    assert FakeDB.last_instance.get_report_calls == [("finland", date(2026, 3, 10))]
    assert calls["rerender"] == [(FakeDB.last_instance, sample_report)]
    assert calls["publish_report"] == [(rerendered_report, output_dir)]
    assert calls["publish_index"] == [output_dir]
    assert calls["publish_feed"] == [(FakeDB.last_instance, "finland", output_dir)]
    assert calls["send_newsletter"] == [(rerendered_report, "reader@example.com")]


def test_publish_command_returns_early_when_report_is_missing(monkeypatch, tmp_path, caplog):
    runner = CliRunner()
    calls: dict[str, list] = {
        "publish_report": [],
        "publish_index": [],
        "publish_feed": [],
        "email": [],
    }

    class FakeDB:
        last_instance = None

        def __init__(self, _path):
            self.get_report_calls = []
            FakeDB.last_instance = self

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get_report(self, region: str, report_date: date):
            self.get_report_calls.append((region, report_date))
            return None

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module.settings, "output_dir", tmp_path / "output")
    monkeypatch.setattr(
        static_site_module,
        "publish_report",
        lambda report, out: calls["publish_report"].append((report, out)),
    )
    monkeypatch.setattr(
        static_site_module,
        "publish_index",
        lambda out: calls["publish_index"].append(out),
    )
    monkeypatch.setattr(
        rss_feed_module,
        "publish_feed",
        lambda db, region, out: calls["publish_feed"].append((db, region, out)),
    )
    monkeypatch.setattr(
        email_module,
        "send_newsletter",
        lambda report, to_override=None: calls["email"].append((report, to_override))
        or 1,
    )

    with caplog.at_level("WARNING"):
        result = runner.invoke(
            main_module.cli,
            [
                "publish",
                "--region",
                "finland",
                "--date",
                "2026-03-10",
                "--to",
                "reader@example.com",
            ],
        )

    assert result.exit_code == 0
    assert FakeDB.last_instance.get_report_calls == [("finland", date(2026, 3, 10))]
    assert "No report found for finland on 2026-03-10" in caplog.text
    assert calls == {"publish_report": [], "publish_index": [], "publish_feed": [], "email": []}


def test_publish_command_persists_report_when_source_link_validation_changes(
    monkeypatch,
    tmp_path,
    sample_report,
):
    runner = CliRunner()
    output_dir = tmp_path / "output"
    calls: dict[str, list] = {
        "publish_report": [],
        "publish_index": [],
        "publish_feed": [],
        "upsert_report": [],
    }

    class FakeDB:
        def __init__(self, _path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get_report(self, region: str, report_date: date):
            return sample_report

        def upsert_report(self, report):
            calls["upsert_report"].append(report)

    def fake_validate_report_source_links(report, region):
        report.full_report_html = "<html>validated</html>"
        return source_links_module.SourceLinkValidationResult(
            checked_count=1,
            unlinked_count=1,
        )

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module.settings, "output_dir", output_dir)
    monkeypatch.setattr(
        source_links_module,
        "validate_report_source_links",
        fake_validate_report_source_links,
    )
    monkeypatch.setattr(
        static_site_module,
        "publish_report",
        lambda report, out: calls["publish_report"].append((report, out)),
    )
    monkeypatch.setattr(
        static_site_module,
        "publish_index",
        lambda out: calls["publish_index"].append(out),
    )
    monkeypatch.setattr(
        rss_feed_module,
        "publish_feed",
        lambda db, region, out: calls["publish_feed"].append((db, region, out)),
    )

    result = runner.invoke(
        main_module.cli,
        ["publish", "--region", "finland", "--date", "2026-03-10"],
    )

    assert result.exit_code == 0
    assert calls["upsert_report"] == [sample_report]
    assert calls["publish_report"] == [(sample_report, output_dir)]
    assert calls["publish_index"] == [output_dir]


def test_site_command_rebuilds_index_and_feed(monkeypatch, tmp_path):
    runner = CliRunner()
    output_dir = tmp_path / "output"
    calls: dict[str, list] = {"publish_index": [], "publish_feed": []}

    class FakeDB:
        last_instance = None

        def __init__(self, _path):
            FakeDB.last_instance = self

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module.settings, "output_dir", output_dir)
    monkeypatch.setattr(
        static_site_module,
        "publish_index",
        lambda out: calls["publish_index"].append(out),
    )
    monkeypatch.setattr(
        rss_feed_module,
        "publish_feed",
        lambda db, region, out: calls["publish_feed"].append((db, region, out)),
    )

    result = runner.invoke(main_module.cli, ["site", "--region", "finland"])

    assert result.exit_code == 0
    assert calls["publish_index"] == [output_dir]
    assert calls["publish_feed"] == [(FakeDB.last_instance, "finland", output_dir)]
    assert output_dir.exists()


def test_research_publish_command_updates_site_without_touching_daily_pipeline(
    monkeypatch,
    tmp_path,
):
    runner = CliRunner()
    output_dir = tmp_path / "output"
    calls: dict[str, list] = {"publish_research_episode": [], "publish_index": []}

    class FakeEntry:
        title = "芬兰Kela住房补贴怎么申请"
        article_path = "research/2026-03-20-housing-benefit.html"
        audio_path = "research/2026-03-20-housing-benefit.mp3"

    monkeypatch.setattr(main_module.settings, "output_dir", output_dir)
    monkeypatch.setattr(
        static_site_module,
        "publish_research_episode",
        lambda episode, out, **kw: calls["publish_research_episode"].append((episode, out))
        or FakeEntry(),
    )
    monkeypatch.setattr(
        static_site_module,
        "publish_index",
        lambda out: calls["publish_index"].append(out),
    )

    result = runner.invoke(
        main_module.cli,
        ["research", "publish", "--episode", "2026-03-20-housing-benefit"],
    )

    assert result.exit_code == 0
    assert calls["publish_research_episode"] == [("2026-03-20-housing-benefit", output_dir)]
    assert calls["publish_index"] == [output_dir]
    assert output_dir.exists()


@pytest.mark.anyio
async def test_generate_updates_audio_metadata_when_audio_is_enabled(
    monkeypatch,
    tmp_path,
    sample_report,
):
    calls: dict[str, list] = {"update_report_audio": []}
    region = make_region_config()

    class FakeDB:
        def __init__(self, _path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def update_report_audio(self, *args):
            calls["update_report_audio"].append(args)

    async def fake_generate_report(db, passed_region, report_date):
        assert passed_region == region
        assert report_date == date(2026, 3, 10)
        return sample_report

    async def fake_generate_audio(
        report,
        output_dir,
        artifacts_dir=None,
        recent_reports=None,
        script_provider=None,
        script_model=None,
    ):
        assert report is sample_report
        assert output_dir == tmp_path
        assert recent_reports == []
        assert script_provider == "openai"
        assert script_model == "gpt-test"
        return generated_audio_module.AudioResult("audio.mp3", "3:10", 1234)

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module, "get_region", lambda slug: region)
    monkeypatch.setattr(main_module.settings, "output_dir", tmp_path)
    monkeypatch.setattr(report_module, "generate_report", fake_generate_report)
    monkeypatch.setattr(report_module, "generate_english_report", lambda *args, **kwargs: None)
    monkeypatch.setattr(generated_audio_module, "generate_audio", fake_generate_audio)

    await main_module._generate("finland", "2026-03-10", False, "openai", "gpt-test")

    assert calls["update_report_audio"] == [
        ("finland", date(2026, 3, 10), "audio.mp3", "3:10", 1234)
    ]
    assert sample_report.audio_path == "audio.mp3"


@pytest.mark.anyio
async def test_generate_persists_report_when_source_link_validation_changes(
    monkeypatch,
    tmp_path,
    sample_report,
):
    calls: dict[str, list] = {"upsert_report": [], "update_report_audio": []}
    region = make_region_config()

    class FakeDB:
        def __init__(self, _path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def upsert_report(self, report):
            calls["upsert_report"].append(report)

        def update_report_audio(self, *args):
            calls["update_report_audio"].append(args)

    async def fake_generate_report(db, passed_region, report_date):
        return sample_report

    async def fake_generate_audio(
        report,
        output_dir,
        artifacts_dir=None,
        recent_reports=None,
        script_provider=None,
        script_model=None,
    ):
        assert report.highlights_md == "validated highlights"
        assert recent_reports == []
        return generated_audio_module.AudioResult("audio.mp3", "3:10", 1234)

    def fake_validate_report_source_links(report, passed_region):
        report.highlights_md = "validated highlights"
        return source_links_module.SourceLinkValidationResult(
            checked_count=1,
            unlinked_count=1,
        )

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module, "get_region", lambda slug: region)
    monkeypatch.setattr(main_module.settings, "output_dir", tmp_path)
    monkeypatch.setattr(report_module, "generate_report", fake_generate_report)
    monkeypatch.setattr(report_module, "generate_english_report", lambda *args, **kwargs: None)
    monkeypatch.setattr(generated_audio_module, "generate_audio", fake_generate_audio)
    monkeypatch.setattr(
        source_links_module,
        "validate_report_source_links",
        fake_validate_report_source_links,
    )

    await main_module._generate("finland", "2026-03-10", False, None, None)

    assert calls["upsert_report"] == [sample_report]
    assert calls["update_report_audio"] == [
        ("finland", date(2026, 3, 10), "audio.mp3", "3:10", 1234)
    ]


@pytest.mark.anyio
async def test_generate_skips_audio_when_flag_is_set(monkeypatch, tmp_path, sample_report):
    calls: dict[str, list] = {"update_report_audio": [], "generate_audio": []}
    region = make_region_config()

    class FakeDB:
        def __init__(self, _path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def update_report_audio(self, *args):
            calls["update_report_audio"].append(args)

    async def fake_generate_report(db, passed_region, report_date):
        return sample_report

    async def fake_generate_audio(*args, **kwargs):
        calls["generate_audio"].append((args, kwargs))
        return generated_audio_module.AudioResult("audio.mp3", "3:10", 1234)

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module, "get_region", lambda slug: region)
    monkeypatch.setattr(main_module.settings, "output_dir", tmp_path)
    monkeypatch.setattr(report_module, "generate_report", fake_generate_report)
    monkeypatch.setattr(report_module, "generate_english_report", lambda *args, **kwargs: None)
    monkeypatch.setattr(generated_audio_module, "generate_audio", fake_generate_audio)

    await main_module._generate("finland", "2026-03-10", True, None, None)

    assert calls["generate_audio"] == []
    assert calls["update_report_audio"] == []


@pytest.mark.anyio
async def test_audio_returns_early_when_report_is_missing(monkeypatch, tmp_path, caplog):
    calls: dict[str, list] = {"update_report_audio": [], "generate_audio": []}

    class FakeDB:
        def __init__(self, _path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get_report(self, region_slug, report_date):
            return None

        def update_report_audio(self, *args):
            calls["update_report_audio"].append(args)

    async def fake_generate_audio(*args, **kwargs):
        calls["generate_audio"].append((args, kwargs))
        return generated_audio_module.AudioResult("audio.mp3", "3:10", 1234)

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module.settings, "output_dir", tmp_path)
    monkeypatch.setattr(generated_audio_module, "generate_audio", fake_generate_audio)

    with caplog.at_level("WARNING"):
        await main_module._audio("finland", "2026-03-10", None, None)

    assert "No report found for finland on 2026-03-10" in caplog.text
    assert calls["generate_audio"] == []
    assert calls["update_report_audio"] == []


@pytest.mark.anyio
async def test_audio_reuses_saved_script_when_requested(monkeypatch, tmp_path, sample_report):
    calls: dict[str, list] = {"update_report_audio": []}

    class FakeDB:
        def __init__(self, _path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get_report(self, region_slug, report_date):
            return sample_report

        def update_report_audio(self, *args):
            calls["update_report_audio"].append(args)

    async def fake_generate_audio(
        report,
        output_dir,
        artifacts_dir=None,
        recent_reports=None,
        script_provider=None,
        script_model=None,
        reuse_saved_script=False,
    ):
        assert report is sample_report
        assert output_dir == tmp_path
        assert recent_reports is None
        assert script_provider == "openai"
        assert script_model == "gpt-test"
        assert reuse_saved_script is True
        return generated_audio_module.AudioResult("audio.mp3", "3:10", 1234)

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module.settings, "output_dir", tmp_path)
    monkeypatch.setattr(generated_audio_module, "generate_audio", fake_generate_audio)

    await main_module._audio("finland", "2026-03-10", "openai", "gpt-test", True)

    assert calls["update_report_audio"] == [
        ("finland", date(2026, 3, 10), "audio.mp3", "3:10", 1234)
    ]


def test_audio_command_accepts_reuse_script_flag(monkeypatch):
    runner = CliRunner()
    calls: dict[str, tuple | None] = {"args": None}

    async def fake_audio(region, report_date, script_provider, script_model, reuse_script):
        calls["args"] = (region, report_date, script_provider, script_model, reuse_script)

    def fake_run(coro):
        loop = py_asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    monkeypatch.setattr(main_module, "_audio", fake_audio)
    monkeypatch.setattr(main_module.asyncio, "run", fake_run)

    result = runner.invoke(
        main_module.cli,
        [
            "audio",
            "--region",
            "finland",
            "--date",
            "2026-03-10",
            "--script-provider",
            "openai",
            "--script-model",
            "gpt-test",
            "--reuse-script",
        ],
    )

    assert result.exit_code == 0
    assert calls["args"] == ("finland", "2026-03-10", "openai", "gpt-test", True)


@pytest.mark.anyio
async def test_run_executes_pipeline_in_order_and_optional_distribution(
    monkeypatch,
    tmp_path,
    sample_report,
):
    order: list[str] = []
    calls: dict[str, list] = {
        "update_report_audio": [],
        "purge_old_data": [],
        "purge_files": [],
    }
    region = make_region_config()

    class FakeDB:
        def __init__(self, _path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get_pending_articles(self, region_slug):
            order.append("get_pending_articles")
            return [make_raw_article(id=1, guid="raw-1")]

        def update_report_audio(self, *args):
            calls["update_report_audio"].append(args)
            order.append("update_report_audio")

        def purge_old_data(self, keep_days):
            calls["purge_old_data"].append(keep_days)
            order.append("purge_old_data")
            return 1

    async def fake_collect_region(db, sources):
        order.append("collect_region")
        return [make_raw_article(id=10, guid="raw-10")]

    async def fake_score_articles(db, pending, passed_region):
        order.append("score_articles")
        assert len(pending) == 1
        assert passed_region == region
        return []

    async def fake_generate_report(db, passed_region, report_date):
        order.append("generate_report")
        assert passed_region == region
        assert report_date == date(2026, 3, 10)
        return sample_report

    async def fake_generate_audio(
        report,
        output_dir,
        artifacts_dir=None,
        recent_reports=None,
        script_provider=None,
        script_model=None,
    ):
        order.append("generate_audio")
        assert report is sample_report
        assert output_dir == tmp_path
        assert recent_reports == []
        assert script_provider == "openai"
        assert script_model == "gpt-test"
        return generated_audio_module.AudioResult("audio.mp3", "3:10", 1234)

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module, "get_region", lambda slug: region)
    monkeypatch.setattr(main_module.settings, "output_dir", tmp_path)
    monkeypatch.setattr(collect_rss_module, "collect_region", fake_collect_region)
    monkeypatch.setattr(scorer_module, "score_articles", fake_score_articles)
    monkeypatch.setattr(report_module, "generate_report", fake_generate_report)
    monkeypatch.setattr(report_module, "generate_english_report", lambda *args, **kwargs: None)
    monkeypatch.setattr(generated_audio_module, "generate_audio", fake_generate_audio)
    monkeypatch.setattr(
        static_site_module,
        "publish_report",
        lambda report, out: order.append("publish_report"),
    )
    monkeypatch.setattr(
        static_site_module,
        "publish_index",
        lambda out: order.append("publish_index"),
    )
    monkeypatch.setattr(
        rss_feed_module,
        "publish_feed",
        lambda db, region_slug, out: order.append("publish_feed"),
    )
    monkeypatch.setattr(
        email_module,
        "send_newsletter",
        lambda report: order.append("send_newsletter") or 1,
    )
    monkeypatch.setattr(
        wechat_module,
        "publish_wechat",
        lambda report: order.append("publish_wechat") or True,
    )
    monkeypatch.setattr(
        static_site_module,
        "purge_old_report_files",
        lambda output_dir, keep_days=7, artifacts_dir=None: calls["purge_files"].append(
            (output_dir, keep_days)
        ),
    )

    await main_module._run(
        "finland",
        "2026-03-10",
        send_email=True,
        send_wechat=True,
        script_provider="openai",
        script_model="gpt-test",
    )

    assert order == [
        "collect_region",
        "get_pending_articles",
        "score_articles",
        "generate_report",
        "generate_audio",
        "update_report_audio",
        "publish_report",
        "publish_index",
        "publish_feed",
        "send_newsletter",
        "publish_wechat",
        "purge_old_data",
    ]
    assert calls["update_report_audio"] == [
        ("finland", date(2026, 3, 10), "audio.mp3", "3:10", 1234)
    ]
    assert calls["purge_old_data"] == [7]
    assert calls["purge_files"] == [(tmp_path, 7)]
    assert (tmp_path / "reports" / "2026-03-10.trace.html").exists()
    assert (tmp_path / "reports" / "2026-03-10.trace.json").exists()
    assert "每日运行记录 2026-03-10" in (
        tmp_path / "reports" / "2026-03-10.trace.md"
    ).read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_run_returns_early_when_no_report_is_generated(monkeypatch, tmp_path):
    order: list[str] = []
    region = make_region_config()

    class FakeDB:
        def __init__(self, _path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get_pending_articles(self, region_slug):
            order.append("get_pending_articles")
            return []

        def update_report_audio(self, *args):
            order.append("update_report_audio")

        def purge_old_data(self, keep_days):
            order.append("purge_old_data")
            return 0

    async def fake_collect_region(db, sources):
        order.append("collect_region")
        return []

    async def fake_generate_report(db, passed_region, report_date):
        order.append("generate_report")
        return None

    monkeypatch.setattr(main_module, "Database", FakeDB)
    monkeypatch.setattr(main_module, "get_region", lambda slug: region)
    monkeypatch.setattr(main_module.settings, "output_dir", tmp_path)
    monkeypatch.setattr(collect_rss_module, "collect_region", fake_collect_region)
    monkeypatch.setattr(report_module, "generate_report", fake_generate_report)
    monkeypatch.setattr(
        static_site_module,
        "publish_report",
        lambda report, out: order.append("publish_report"),
    )
    monkeypatch.setattr(
        static_site_module,
        "publish_index",
        lambda out: order.append("publish_index"),
    )
    monkeypatch.setattr(
        rss_feed_module,
        "publish_feed",
        lambda db, region_slug, out: order.append("publish_feed"),
    )

    await main_module._run("finland", "2026-03-10", False, False, None, None)

    assert order == ["collect_region", "get_pending_articles", "generate_report"]
    trace_payload = json.loads(
        (tmp_path / "reports" / "2026-03-10.trace.json").read_text(encoding="utf-8")
    )
    assert trace_payload["status"] == "no_report"
    assert trace_payload["stages"][2]["status"] == "no_report"
    assert trace_payload["stages"][3]["status"] == "skipped"
