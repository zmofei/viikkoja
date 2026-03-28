import logging

from newsbot.distribute import email as email_module


def test_send_newsletter_uses_first_highlight_as_subject(monkeypatch, sample_report):
    sent_payloads = []
    report = sample_report.model_copy(
        update={
            "highlights_md": (
                "1. 🏛️ **芬兰政府宣布新预算方案**[[1]](https://example.com/budget)\n"
                "2. **赫尔辛基地铁延伸线**开通测试运行。"
            )
        }
    )

    monkeypatch.setattr(email_module.settings, "email_enabled", True)
    monkeypatch.setattr(email_module.settings, "resend_api_key", "test-key")
    monkeypatch.setattr(email_module.settings, "email_from", "周观 <daily@viikkoja.fi>")
    monkeypatch.setattr(email_module.settings, "email_reply_to", "")
    monkeypatch.setattr(email_module.settings, "subscribe_api", "https://subscribe.example.com")
    monkeypatch.setattr(email_module, "_get_resend_contacts", lambda: ["reader@example.com"])
    monkeypatch.setattr(
        email_module.resend.Emails,
        "send",
        lambda payload: sent_payloads.append(payload),
    )

    sent = email_module.send_newsletter(report)

    assert sent == 1
    assert sent_payloads[0]["subject"] == "🇫🇮 芬兰政府宣布新预算方案"


def test_send_newsletter_includes_reply_to(monkeypatch, sample_report):
    sent_payloads = []

    monkeypatch.setattr(email_module.settings, "email_enabled", True)
    monkeypatch.setattr(email_module.settings, "resend_api_key", "test-key")
    monkeypatch.setattr(email_module.settings, "email_from", "周观 <daily@viikkoja.fi>")
    monkeypatch.setattr(email_module.settings, "email_reply_to", "reply@example.com")
    monkeypatch.setattr(email_module.settings, "subscribe_api", "https://subscribe.example.com")
    monkeypatch.setattr(email_module, "_get_resend_contacts", lambda: ["reader@example.com"])
    monkeypatch.setattr(
        email_module.resend.Emails,
        "send",
        lambda payload: sent_payloads.append(payload),
    )

    sent = email_module.send_newsletter(sample_report)

    assert sent == 1
    assert len(sent_payloads) == 1
    assert sent_payloads[0]["from"] == "周观早报 <daily@viikkoja.fi>"
    assert sent_payloads[0]["reply_to"] == "reply@example.com"
    assert sent_payloads[0]["to"] == ["reader@example.com"]


def test_send_newsletter_reads_all_articles_from_report(monkeypatch, sample_report):
    captured = {}

    class _CapturingTemplate:
        def render(self, **kwargs):
            captured.update(kwargs)
            return "<html></html>"

    class _TemplateEnv:
        def get_template(self, name):
            return _CapturingTemplate()

    monkeypatch.setattr(email_module.settings, "email_enabled", True)
    monkeypatch.setattr(email_module.settings, "resend_api_key", "test-key")
    monkeypatch.setattr(email_module.settings, "email_from", "周观 <daily@viikkoja.fi>")
    monkeypatch.setattr(email_module.settings, "email_reply_to", "")
    monkeypatch.setattr(email_module.settings, "subscribe_api", "https://subscribe.example.com")
    monkeypatch.setattr(email_module, "_get_resend_contacts", lambda: ["reader@example.com"])
    monkeypatch.setattr(email_module, "get_template_env", lambda: _TemplateEnv())
    monkeypatch.setattr(email_module.resend.Emails, "send", lambda payload: None)

    sent = email_module.send_newsletter(sample_report)

    assert sent == 1
    assert len(captured["all_articles"]) == 2
    assert captured["all_articles"][0]["title_zh"] == "芬兰政府宣布新预算方案"
    assert captured["all_articles"][1]["title_zh"] == "Nokia发布新一代网络设备"
    assert [group["name"] for group in captured["article_groups"]] == ["政治与政府", "科技"]


def test_send_newsletter_logs_when_email_disabled(monkeypatch, sample_report, caplog):
    monkeypatch.setattr(email_module.settings, "email_enabled", False)
    monkeypatch.setattr(email_module.settings, "resend_api_key", "test-key")

    with caplog.at_level(logging.WARNING):
        sent = email_module.send_newsletter(sample_report)

    assert sent == 0
    assert "NEWSBOT_EMAIL_ENABLED is false, skipping email" in caplog.text
