from datetime import date, datetime, timedelta, timezone

from newsbot.distribute import static_site as static_site_module


def test_publish_index_scans_latest_reports_and_writes_site_files(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    reports_dir = output_dir / "reports"
    reports_dir.mkdir(parents=True)

    for day in range(1, 9):
        report_date = date(2026, 3, day)
        (reports_dir / f"{report_date.isoformat()}.html").write_text(
            (
                "<html><body>"
                f"<p>{day} 条新闻</p>"
                f'<div class="hl-title"><strong>标题 {day}</strong> [{day}]</div>'
                "</body></html>"
            ),
            encoding="utf-8",
        )

    captured: dict[str, object] = {}

    class FakeTemplate:
        def render(self, **kwargs):
            captured.update(kwargs)
            return "<html>index</html>"

    class FakeTemplateEnv:
        def get_template(self, name: str):
            assert name == "index.html.j2"
            return FakeTemplate()

    monkeypatch.setattr(static_site_module, "get_template_env", lambda: FakeTemplateEnv())
    monkeypatch.setattr(
        static_site_module,
        "get_random_quote",
        lambda: {"text": "test", "author": "a", "source": "b"},
    )
    monkeypatch.setattr(static_site_module.settings, "base_url", "https://viikkoja.fi")
    monkeypatch.setattr(static_site_module.settings, "subscribe_api", "https://subscribe.example.com")

    static_site_module.publish_index(output_dir)

    reports = captured["reports"]
    assert len(reports) == 8
    assert [report.stem for report in reports] == [
        "2026-03-08",
        "2026-03-07",
        "2026-03-06",
        "2026-03-05",
        "2026-03-04",
        "2026-03-03",
        "2026-03-02",
        "2026-03-01",
    ]
    assert reports[0].headline == "标题 8"
    assert captured["subscribe_api"] == "https://subscribe.example.com"
    assert captured["page_title"] == "周观"
    assert (output_dir / "index.html").read_text(encoding="utf-8") == "<html>index</html>"
    sitemap = (output_dir / "sitemap.xml").read_text(encoding="utf-8")
    assert "https://viikkoja.fi/reports/2026-03-08.html" in sitemap
    assert "https://viikkoja.fi/reports/2026-03-01.html" in sitemap
    assert (output_dir / "robots.txt").exists()
    assert (output_dir / "llms.txt").exists()
    assert (output_dir / "icon.svg").exists()


def test_publish_index_uses_only_bold_highlight_title_for_headline(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    reports_dir = output_dir / "reports"
    reports_dir.mkdir(parents=True)
    report_date = date(2026, 3, 15)
    (reports_dir / f"{report_date.isoformat()}.html").write_text(
        "".join(
            [
                "<html><body>",
                "<p>20 条新闻</p>",
                '<div class="hl-title">📰 <strong>',
                "由于政府削减，国民学院的未来岌岌可危——技能和工作岗位正在消失",
                "</strong>",
                "：芬兰政府削减了对移民教育的资金，可能导致38,000名移民失去教育机会。",
                '<a href=\"https://example.com\">[1]</a></div>',
                "</body></html>",
            ]
        ),
        encoding="utf-8",
    )

    captured: dict[str, object] = {}

    class FakeTemplate:
        def render(self, **kwargs):
            captured.update(kwargs)
            return "<html>index</html>"

    class FakeTemplateEnv:
        def get_template(self, name: str):
            assert name == "index.html.j2"
            return FakeTemplate()

    monkeypatch.setattr(static_site_module, "get_template_env", lambda: FakeTemplateEnv())
    monkeypatch.setattr(
        static_site_module,
        "get_random_quote",
        lambda: {"text": "test", "author": "a", "source": "b"},
    )
    monkeypatch.setattr(static_site_module.settings, "base_url", "https://viikkoja.fi")
    monkeypatch.setattr(static_site_module.settings, "subscribe_api", "")

    static_site_module.publish_index(output_dir)

    reports = captured["reports"]
    assert reports[0].headline == "由于政府削减，国民学院的未来岌岌可危——技能和工作岗位正在消失"


def test_publish_index_prefers_evening_report_for_same_day_new_badge(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    reports_dir = output_dir / "reports"
    reports_dir.mkdir(parents=True)

    (reports_dir / "2026-03-25.html").write_text(
        (
            "<html><body>"
            "<p>20 条新闻</p>"
            '<div class="hl-title"><strong>早报标题</strong></div>'
            "</body></html>"
        ),
        encoding="utf-8",
    )
    (reports_dir / "2026-03-25-evening.html").write_text(
        (
            "<html><body>"
            "<p>20 条新闻</p>"
            '<div class="hl-title"><strong>晚报标题</strong></div>'
            "</body></html>"
        ),
        encoding="utf-8",
    )

    captured: dict[str, object] = {}

    class FakeTemplate:
        def render(self, **kwargs):
            captured.update(kwargs)
            return "<html>index</html>"

    class FakeTemplateEnv:
        def get_template(self, name: str):
            assert name == "index.html.j2"
            return FakeTemplate()

    monkeypatch.setattr(static_site_module, "get_template_env", lambda: FakeTemplateEnv())
    monkeypatch.setattr(
        static_site_module,
        "get_random_quote",
        lambda: {"text": "test", "author": "a", "source": "b"},
    )
    monkeypatch.setattr(static_site_module.settings, "base_url", "https://viikkoja.fi")
    monkeypatch.setattr(static_site_module.settings, "subscribe_api", "")

    static_site_module.publish_index(output_dir)

    reports = captured["reports"]
    assert [report.stem for report in reports[:2]] == ["2026-03-25-evening", "2026-03-25"]
    assert reports[0].headline == "晚报标题"


def test_research_publish_and_index_scan_are_decoupled(monkeypatch, tmp_path):
    episodes_dir = tmp_path / "episodes"
    episode_id = "2026-03-20-housing-benefit"
    episode_dir = episodes_dir / episode_id
    output_dir = tmp_path / "output"

    (episode_dir / "sources").mkdir(parents=True)
    (episode_dir / "meta.json").write_text(
        (
            '{'
            '"id": "2026-03-20-housing-benefit",'
            '"region": "finland",'
            '"status": "published",'
            '"created_at": "2026-03-20T10:00:00",'
            '"updated_at": "2026-03-20T12:00:00"'
            '}'
        ),
        encoding="utf-8",
    )
    (episode_dir / "brief.json").write_text(
        (
            '{'
            '"topic": "芬兰Kela住房补贴",'
            '"public_title": "芬兰Kela住房补贴怎么申请：一般住房补贴与学生住房补贴",'
            '"url_slug": "asumistuki",'
            '"audience": "芬兰华人",'
            '"tone": "informative",'
            '"target_length_minutes": 15,'
            '"seed_urls": [],'
            '"allowed_domains": [],'
            '"max_follow_pages": 20,'
            '"max_depth": 2,'
            '"must_cover": [],'
            '"must_avoid": [],'
            '"sensitive": false,'
            '"approved": true,'
            '"approved_at": null'
            '}'
        ),
        encoding="utf-8",
    )
    (episode_dir / "final_script.md").write_text(
        (
            "这是导语，先讲清楚普通上班族和学生最关心的申请门槛。\n\n"
            "## 申请步骤\n\n"
            "先登录 OmaKela，再准备租约和收入信息。"
        ),
        encoding="utf-8",
    )
    (episode_dir / "sources" / "primary.json").write_text(
        (
            '[{"url": "https://www.kela.fi/asumistuki",'
            '"title": "Asumistuki",'
            '"source_class": "primary",'
            '"language": "fi",'
            '"notes": ""}]'
        ),
        encoding="utf-8",
    )
    (episode_dir / "podcast.mp3").write_bytes(b"fake mp3")

    monkeypatch.setattr(static_site_module.settings, "episodes_dir", episodes_dir)
    monkeypatch.setattr(static_site_module.settings, "base_url", "https://viikkoja.fi")
    monkeypatch.setattr(static_site_module.settings, "subscribe_api", "")
    monkeypatch.setattr(static_site_module.settings, "research_primary_host_swap_probability", 0.0)
    monkeypatch.setattr(
        static_site_module,
        "_fetch_hero_image",
        lambda: "https://img.example.com/research-hero.jpg",
    )
    monkeypatch.setattr(
        static_site_module,
        "get_random_quote",
        lambda: {"text": "test", "author": "a", "source": "b"},
    )

    entry = static_site_module.publish_research_episode(episode_id, output_dir)

    assert entry.title == "芬兰Kela住房补贴怎么申请：一般住房补贴与学生住房补贴"
    page_path = output_dir / "research" / "asumistuki.html"
    audio_path = output_dir / "research" / "asumistuki.mp3"
    meta_path = output_dir / "research" / "asumistuki.meta.json"
    assert page_path.exists()
    assert audio_path.read_bytes() == b"fake mp3"
    assert meta_path.exists()
    page_html = page_path.read_text(encoding="utf-8")
    assert '<div class="hero">' in page_html
    assert 'src="https://img.example.com/research-hero.jpg"' in page_html
    assert "🎙️ 大伟 · 志远" in page_html
    assert 'src="asumistuki.mp3"' in page_html
    assert "官方资料" not in page_html

    monkeypatch.setattr(static_site_module.settings, "episodes_dir", tmp_path / "missing")
    static_site_module.publish_index(output_dir)

    home = (output_dir / "index.html").read_text(encoding="utf-8")
    assert "芬兰Kela住房补贴怎么申请：一般住房补贴与学生住房补贴" in home
    assert "阅读全文" not in home
    assert 'href="research/asumistuki.html"' in home
    sitemap = (output_dir / "sitemap.xml").read_text(encoding="utf-8")
    assert "https://viikkoja.fi/research/asumistuki.html" in sitemap


def test_research_publish_renders_inline_citations_as_source_links(monkeypatch, tmp_path):
    episodes_dir = tmp_path / "episodes"
    episode_id = "2026-03-20-housing-benefit"
    episode_dir = episodes_dir / episode_id
    output_dir = tmp_path / "output"

    (episode_dir / "sources").mkdir(parents=True)
    (episode_dir / "meta.json").write_text(
        (
            '{'
            '"id": "2026-03-20-housing-benefit",'
            '"region": "finland",'
            '"status": "published",'
            '"created_at": "2026-03-20T10:00:00",'
            '"updated_at": "2026-03-20T12:00:00"'
            '}'
        ),
        encoding="utf-8",
    )
    (episode_dir / "brief.json").write_text(
        (
            '{'
            '"topic": "芬兰Kela住房补贴",'
            '"public_title": "芬兰Kela住房补贴怎么申请：一般住房补贴与学生住房补贴",'
            '"url_slug": "asumistuki",'
            '"audience": "芬兰华人",'
            '"tone": "informative",'
            '"target_length_minutes": 15,'
            '"seed_urls": [],'
            '"allowed_domains": [],'
            '"max_follow_pages": 20,'
            '"max_depth": 2,'
            '"must_cover": [],'
            '"must_avoid": [],'
            '"sensitive": false,'
            '"approved": true,'
            '"approved_at": null'
            '}'
        ),
        encoding="utf-8",
    )
    (episode_dir / "final_script.md").write_text(
        "这是一段开头说明[1][2]。\n\n第二段才开始展开细节[2]。",
        encoding="utf-8",
    )
    (episode_dir / "sources" / "primary.json").write_text(
        (
            '['
            '{"url": "https://www.kela.fi/asumistuki",'
            '"title": "Asumistuki",'
            '"source_class": "primary",'
            '"language": "fi",'
            '"notes": ""},'
            '{"url": "https://www.kela.fi/yleinen-asumistuki",'
            '"title": "Yleinen asumistuki",'
            '"source_class": "primary",'
            '"language": "fi",'
            '"notes": ""}'
            ']'
        ),
        encoding="utf-8",
    )
    (episode_dir / "podcast.mp3").write_bytes(b"fake mp3")

    monkeypatch.setattr(static_site_module.settings, "episodes_dir", episodes_dir)
    monkeypatch.setattr(static_site_module.settings, "base_url", "https://viikkoja.fi")
    monkeypatch.setattr(static_site_module.settings, "subscribe_api", "")
    monkeypatch.setattr(static_site_module.settings, "research_primary_host_swap_probability", 0.0)
    monkeypatch.setattr(
        static_site_module,
        "_fetch_hero_image",
        lambda: "https://img.example.com/research-hero.jpg",
    )
    monkeypatch.setattr(
        static_site_module,
        "get_random_quote",
        lambda: {"text": "test", "author": "a", "source": "b"},
    )

    static_site_module.publish_research_episode(episode_id, output_dir)

    page_html = (output_dir / "research" / "asumistuki.html").read_text(encoding="utf-8")
    meta_json = (output_dir / "research" / "asumistuki.meta.json").read_text(encoding="utf-8")
    assert 'href="https://www.kela.fi/asumistuki"' in page_html
    assert 'href="https://www.kela.fi/yleinen-asumistuki"' in page_html
    assert "<p>这是一段开头说明。</p>" in page_html
    assert '第二段才开始展开细节<a href="https://www.kela.fi/yleinen-asumistuki"' in page_html
    assert "[1]" not in meta_json


def test_research_publish_uses_article_source_city_names_verbatim(monkeypatch, tmp_path):
    episodes_dir = tmp_path / "episodes"
    episode_id = "2026-03-20-housing-benefit"
    episode_dir = episodes_dir / episode_id
    output_dir = tmp_path / "output"

    (episode_dir / "sources").mkdir(parents=True)
    (episode_dir / "meta.json").write_text(
        (
            '{'
            '"id": "2026-03-20-housing-benefit",'
            '"region": "finland",'
            '"status": "published",'
            '"created_at": "2026-03-20T10:00:00",'
            '"updated_at": "2026-03-20T12:00:00"'
            '}'
        ),
        encoding="utf-8",
    )
    (episode_dir / "brief.json").write_text(
        (
            '{'
            '"topic": "芬兰Kela住房补贴",'
            '"public_title": "芬兰Kela住房补贴怎么申请：一般住房补贴与学生住房补贴",'
            '"url_slug": "asumistuki",'
            '"audience": "芬兰华人",'
            '"tone": "informative",'
            '"target_length_minutes": 15,'
            '"seed_urls": [],'
            '"allowed_domains": [],'
            '"max_follow_pages": 20,'
            '"max_depth": 2,'
            '"must_cover": [],'
            '"must_avoid": [],'
            '"sensitive": false,'
            '"approved": true,'
            '"approved_at": null'
            '}'
        ),
        encoding="utf-8",
    )
    (episode_dir / "final_script.md").write_text(
        (
            "赫尔辛基（Helsinki）的上限更高，图尔库（Turku）的例子也很常见。\n\n"
            "后面再提赫尔辛基时，就不必重复括注了。"
        ),
        encoding="utf-8",
    )
    (episode_dir / "sources" / "primary.json").write_text(
        (
            '[{"url": "https://www.kela.fi/asumistuki",'
            '"title": "Asumistuki",'
            '"source_class": "primary",'
            '"language": "fi",'
            '"notes": ""}]'
        ),
        encoding="utf-8",
    )
    (episode_dir / "podcast.mp3").write_bytes(b"fake mp3")

    monkeypatch.setattr(static_site_module.settings, "episodes_dir", episodes_dir)
    monkeypatch.setattr(static_site_module.settings, "base_url", "https://viikkoja.fi")
    monkeypatch.setattr(static_site_module.settings, "subscribe_api", "")
    monkeypatch.setattr(static_site_module.settings, "research_primary_host_swap_probability", 0.0)
    monkeypatch.setattr(
        static_site_module,
        "_fetch_hero_image",
        lambda: "https://img.example.com/research-hero.jpg",
    )
    monkeypatch.setattr(
        static_site_module,
        "get_random_quote",
        lambda: {"text": "test", "author": "a", "source": "b"},
    )

    static_site_module.publish_research_episode(episode_id, output_dir)

    page_html = (output_dir / "research" / "asumistuki.html").read_text(encoding="utf-8")
    assert "赫尔辛基（Helsinki）" in page_html
    assert "图尔库（Turku）" in page_html
    assert "<p>赫尔辛基（Helsinki）的上限更高，图尔库（Turku）的例子也很常见。</p>" in page_html


def test_publish_research_episode_reuses_latest_report_hero_when_fetch_fails(
    monkeypatch, tmp_path,
):
    episodes_dir = tmp_path / "episodes"
    episode_id = "2026-03-20-housing-benefit"
    episode_dir = episodes_dir / episode_id
    output_dir = tmp_path / "output"
    reports_dir = output_dir / "reports"

    (episode_dir / "sources").mkdir(parents=True)
    reports_dir.mkdir(parents=True)
    (reports_dir / "2026-03-22.html").write_text(
        '<html><body><div class="hero"><img src="https://img.example.com/daily-hero.jpg"></div></body></html>',
        encoding="utf-8",
    )
    (episode_dir / "meta.json").write_text(
        (
            '{'
            '"id": "2026-03-20-housing-benefit",'
            '"region": "finland",'
            '"status": "published",'
            '"created_at": "2026-03-20T10:00:00",'
            '"updated_at": "2026-03-20T12:00:00"'
            '}'
        ),
        encoding="utf-8",
    )
    (episode_dir / "brief.json").write_text(
        (
            '{'
            '"topic": "芬兰Kela住房补贴",'
            '"public_title": "芬兰Kela住房补贴怎么申请：一般住房补贴与学生住房补贴",'
            '"url_slug": "asumistuki",'
            '"audience": "芬兰华人",'
            '"tone": "informative",'
            '"target_length_minutes": 15,'
            '"seed_urls": [],'
            '"allowed_domains": [],'
            '"max_follow_pages": 20,'
            '"max_depth": 2,'
            '"must_cover": [],'
            '"must_avoid": [],'
            '"sensitive": false,'
            '"approved": true,'
            '"approved_at": null'
            '}'
        ),
        encoding="utf-8",
    )
    (episode_dir / "final_script.md").write_text("正文", encoding="utf-8")
    (episode_dir / "sources" / "primary.json").write_text(
        (
            '[{"url": "https://www.kela.fi/asumistuki",'
            '"title": "Asumistuki",'
            '"source_class": "primary",'
            '"language": "fi",'
            '"notes": ""}]'
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(static_site_module.settings, "episodes_dir", episodes_dir)
    monkeypatch.setattr(static_site_module.settings, "base_url", "https://viikkoja.fi")
    monkeypatch.setattr(static_site_module.settings, "research_primary_host_swap_probability", 0.0)
    monkeypatch.setattr(static_site_module, "_fetch_hero_image", lambda: "")

    static_site_module.publish_research_episode(episode_id, output_dir)

    page_html = (output_dir / "research" / "asumistuki.html").read_text(encoding="utf-8")
    assert 'src="https://img.example.com/daily-hero.jpg"' in page_html


def test_publish_research_episode_shows_source_labels_when_classes_are_mixed(
    monkeypatch, tmp_path,
):
    episodes_dir = tmp_path / "episodes"
    episode_id = "2026-03-20-housing-benefit"
    episode_dir = episodes_dir / episode_id
    output_dir = tmp_path / "output"

    (episode_dir / "sources").mkdir(parents=True)
    (episode_dir / "meta.json").write_text(
        (
            '{'
            '"id": "2026-03-20-housing-benefit",'
            '"region": "finland",'
            '"status": "published",'
            '"created_at": "2026-03-20T10:00:00",'
            '"updated_at": "2026-03-20T12:00:00"'
            '}'
        ),
        encoding="utf-8",
    )
    (episode_dir / "brief.json").write_text(
        (
            '{'
            '"topic": "芬兰Kela住房补贴",'
            '"public_title": "芬兰Kela住房补贴怎么申请：一般住房补贴与学生住房补贴",'
            '"url_slug": "asumistuki",'
            '"audience": "芬兰华人",'
            '"tone": "informative",'
            '"target_length_minutes": 15,'
            '"seed_urls": [],'
            '"allowed_domains": [],'
            '"max_follow_pages": 20,'
            '"max_depth": 2,'
            '"must_cover": [],'
            '"must_avoid": [],'
            '"sensitive": false,'
            '"approved": true,'
            '"approved_at": null'
            '}'
        ),
        encoding="utf-8",
    )
    (episode_dir / "final_script.md").write_text("正文", encoding="utf-8")
    (episode_dir / "sources" / "primary.json").write_text(
        (
            '[{"url": "https://www.kela.fi/asumistuki",'
            '"title": "Asumistuki",'
            '"source_class": "primary",'
            '"language": "fi",'
            '"notes": ""}]'
        ),
        encoding="utf-8",
    )
    (episode_dir / "sources" / "secondary.json").write_text(
        (
            '[{"url": "https://yle.fi/a/74-12345678",'
            '"title": "YLE housing story",'
            '"source_class": "secondary",'
            '"language": "fi",'
            '"notes": ""}]'
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(static_site_module.settings, "episodes_dir", episodes_dir)
    monkeypatch.setattr(static_site_module.settings, "base_url", "https://viikkoja.fi")
    monkeypatch.setattr(static_site_module.settings, "research_primary_host_swap_probability", 0.0)
    monkeypatch.setattr(static_site_module, "_fetch_hero_image", lambda: "")

    static_site_module.publish_research_episode(episode_id, output_dir)

    page_html = (output_dir / "research" / "asumistuki.html").read_text(encoding="utf-8")
    assert "官方资料" in page_html
    assert "媒体整理" in page_html


def test_publish_english_index_omits_redundant_article_count(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    reports_dir = output_dir / "en" / "reports"
    reports_dir.mkdir(parents=True)
    report_date = date(2026, 3, 19)
    (reports_dir / f"{report_date.isoformat()}.html").write_text(
        (
            "<html><body>"
            "<p>20 articles</p>"
            '<div class="hl-title">💰 <strong>Mortgage costs react to Iran war</strong>'
            '<a href="https://example.com">[1]</a></div>'
            "</body></html>"
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(static_site_module.settings, "base_url", "https://viikkoja.fi")

    static_site_module.publish_english_index(output_dir)

    html = (output_dir / "en" / "index.html").read_text(encoding="utf-8")
    assert "Mortgage costs react to Iran war" in html
    assert "· 20 articles" not in html


def test_publish_report_adds_seo_metadata_and_footer(monkeypatch, tmp_path, sample_report):
    output_dir = tmp_path / "output"
    report = sample_report.model_copy(
        update={
            "date": date(2026, 3, 12),
            "article_count": 3,
            "generated_at": datetime(2026, 3, 12, 12, 0, tzinfo=timezone.utc),
            "full_report_html": (
                "<html><head><title>周观</title></head><body><main>内容</main>"
                "  <script>console.log('x')</script></body></html>"
            ),
        }
    )

    monkeypatch.setattr(static_site_module.settings, "base_url", "https://viikkoja.fi")

    static_site_module.publish_report(report, output_dir)

    html = (output_dir / "reports" / "2026-03-12.html").read_text(encoding="utf-8")
    assert html.count('rel="canonical"') == 1
    assert '<meta property="og:site_name" content="芬兰日报">' in html
    assert '<script type="application/ld+json">' in html
    assert (
        "<footer><p>原始新闻来源见页面内原文链接；"
        "如需引用事实，请优先引用原始媒体报道。</p>" in html
    )
    assert 'href="https://viikkoja.fi/feed.xml"' in html
    assert (output_dir / "icon.svg").exists()


def test_purge_old_report_files_removes_only_expired_report_artifacts(tmp_path):
    reports_dir = tmp_path / "output" / "reports"
    reports_dir.mkdir(parents=True)
    old_date = date.today() - timedelta(days=8)
    boundary_date = date.today() - timedelta(days=7)

    old_files = [
        reports_dir / f"{old_date.isoformat()}.html",
        reports_dir / f"{old_date.isoformat()}.mp3",
        reports_dir / f"{old_date.isoformat()}.script.json",
        reports_dir / f"{old_date.isoformat()}.trace.html",
    ]
    for path in old_files:
        path.write_text("old", encoding="utf-8")

    keep_file = reports_dir / f"{boundary_date.isoformat()}.html"
    keep_file.write_text("keep", encoding="utf-8")
    extra_file = reports_dir / "notes.txt"
    extra_file.write_text("notes", encoding="utf-8")

    removed = static_site_module.purge_old_report_files(tmp_path / "output", keep_days=7)

    assert removed == 4
    assert not any(path.exists() for path in old_files)
    assert keep_file.exists()
    assert extra_file.exists()
