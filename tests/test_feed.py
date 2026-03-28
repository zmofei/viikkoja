import xml.etree.ElementTree as ET

from newsbot.distribute.rss_feed import publish_feed

ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"
ATOM_NS = "http://www.w3.org/2005/Atom"


def _parse_feed(feed_path):
    """Parse feed.xml and return ElementTree root with namespaces registered."""
    ET.register_namespace("itunes", ITUNES_NS)
    ET.register_namespace("atom", ATOM_NS)
    return ET.parse(str(feed_path)).getroot()


def test_publish_feed_creates_xml(db_with_report, tmp_path):
    """publish_feed() produces a feed.xml file."""
    db, _ = db_with_report
    publish_feed(db, "finland", tmp_path, base_url="https://example.com")
    assert (tmp_path / "feed.xml").exists()


def test_feed_has_enclosure_with_length(db_with_report, tmp_path):
    """<enclosure> tag includes length attribute matching audio_size."""
    db, report = db_with_report
    publish_feed(db, "finland", tmp_path, base_url="https://example.com")

    root = _parse_feed(tmp_path / "feed.xml")
    items = root.findall(".//item")
    assert len(items) == 1

    enclosure = items[0].find("enclosure")
    assert enclosure is not None
    assert enclosure.get("type") == "audio/mpeg"
    assert enclosure.get("length") == str(report.audio_size)
    assert "2026-03-10.mp3" in enclosure.get("url", "")


def test_feed_has_itunes_duration(db_with_report, tmp_path):
    """<itunes:duration> uses the audio_duration value from the report."""
    db, report = db_with_report
    publish_feed(db, "finland", tmp_path, base_url="https://example.com")

    root = _parse_feed(tmp_path / "feed.xml")
    item = root.find(".//item")
    duration = item.find(f"{{{ITUNES_NS}}}duration")
    assert duration is not None
    assert duration.text == report.audio_duration


def test_feed_item_title_matches_homepage_style(tmp_db, sample_report, tmp_path):
    report = sample_report.model_copy(
        update={
            "date": sample_report.date.replace(day=19),
            "full_report_html": (
                "<html><body>"
                '<div class="hl-title">🌍 <strong>欧盟领导人召开峰会</strong>'
                '<a href="https://example.com">[1]</a></div>'
                "</body></html>"
            ),
        }
    )
    tmp_db.upsert_report(report)

    publish_feed(tmp_db, "finland", tmp_path, base_url="https://example.com")

    root = _parse_feed(tmp_path / "feed.xml")
    item = root.find(".//item")
    title = item.find("title")
    assert title is not None
    assert title.text == "周四 19-03 · 欧盟领导人召开峰会"


def test_feed_no_enclosure_without_audio(tmp_db, sample_report_no_audio, tmp_path):
    """Report without audio_path should not have <enclosure> in its item."""
    tmp_db.upsert_report(sample_report_no_audio)
    publish_feed(tmp_db, "finland", tmp_path, base_url="https://example.com")

    root = _parse_feed(tmp_path / "feed.xml")
    item = root.find(".//item")
    assert item is not None

    enclosure = item.find("enclosure")
    assert enclosure is None

    duration = item.find(f"{{{ITUNES_NS}}}duration")
    assert duration is None


def test_feed_has_itunes_namespace(db_with_report, tmp_path):
    """RSS feed declares iTunes namespace and has podcast metadata."""
    db, _ = db_with_report
    publish_feed(db, "finland", tmp_path, base_url="https://example.com")

    feed_text = (tmp_path / "feed.xml").read_text(encoding="utf-8")

    # Namespace declaration
    assert "xmlns:itunes" in feed_text
    assert ITUNES_NS in feed_text

    # Podcast metadata in channel
    root = _parse_feed(tmp_path / "feed.xml")
    channel = root.find("channel")
    assert channel.find(f"{{{ITUNES_NS}}}author") is not None
    assert channel.find(f"{{{ITUNES_NS}}}summary") is not None
    assert channel.find(f"{{{ITUNES_NS}}}category") is not None
    assert channel.find(f"{{{ITUNES_NS}}}explicit") is not None
