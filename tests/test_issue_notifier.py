"""Operator mirror for issue reports — ``app/services/issue_notifier.py``.

One ``{"text": ...}`` POST per filed report, best-effort (never raises), to
whichever incoming webhook the operator configured (``issues.webhook_url`` /
env ``AGNES_ISSUES_WEBHOOK_URL``). The record in ``issue_reports`` stays the
source of truth regardless of delivery outcome.
"""

from __future__ import annotations

from app.services import issue_notifier as n


def _row(**over):
    base = {
        "id": "iss_abc",
        "number": 42,
        "kind": "bug",
        "title": "Tables render raw while streaming",
        "body": "During streaming I see raw | and --- until the answer completes. " * 10,
        "created_by_email": "analyst@example.com",
        "page_url": "https://agnes.example.com/chat?session=35b6",
        "context_json": {"app_version": "0.98.3", "app_commit": "95bc14b", "chat_session_id": "35b6"},
        "screenshot_path": "issues/iss_abc/screenshot.png",
    }
    base.update(over)
    return base


def test_text_names_number_kind_title_page_version_and_links(monkeypatch):
    monkeypatch.setattr(n, "_issue_reporting_page_available", lambda: True)
    text = n.build_text(_row(), public_base_url="https://agnes.example.com")
    assert text.startswith("New issue #42 from analyst@example.com")
    # The kind is deliberately absent: nothing sets it any more, so printing
    # it would put a constant "(bug)" on every message an operator reads as a
    # classification.
    assert "(bug)" not in text
    assert "Tables render raw while streaming" in text
    assert "https://agnes.example.com/chat?session=35b6" in text
    assert "0.98.3 (95bc14b)" in text
    assert "https://agnes.example.com/api/issues/iss_abc/screenshot" in text
    # Both routes to the report, on ONE line: the operator reading this in
    # Slack is one click from the queue, the one reading it in a terminal
    # still has the command (#2640).
    show = next(line for line in text.splitlines() if line.startswith("Show: "))
    assert show == ("Show: https://agnes.example.com/admin/issues?report=42  ·  agnes admin issue show 42  (admin)")
    excerpt_line = next(line for line in text.splitlines() if line.startswith("> "))
    assert len(excerpt_line) <= 305 and "\n" not in excerpt_line


def test_show_line_drops_the_dead_admin_link_when_the_page_is_gated(monkeypatch):
    """TCRD-396: with `issue_reports` off (its default), the API this
    notifier fires from keeps accepting reports, but `/admin/issues` 302s
    home — a mirrored link an operator cannot follow. The CLI command needs
    neither the switch nor a Postgres-backed UI, so it stays."""
    monkeypatch.setattr(n, "_issue_reporting_page_available", lambda: False)
    text = n.build_text(_row(), public_base_url="https://agnes.example.com")
    show = next(line for line in text.splitlines() if line.startswith("Show: "))
    assert show == "Show: agnes admin issue show 42  (admin)"
    assert "/admin/issues" not in text


def test_issue_reporting_page_available_requires_switch_and_postgres(monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    assert n._issue_reporting_page_available() is True

    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    assert n._issue_reporting_page_available() is False

    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    assert n._issue_reporting_page_available() is False


def test_report_link_survives_a_report_with_no_screenshot(monkeypatch):
    """The screenshot is optional, and the report link must not inherit that."""
    monkeypatch.setattr(n, "_issue_reporting_page_available", lambda: True)
    text = n.build_text(_row(screenshot_path=None), public_base_url="https://agnes.example.com")
    assert "https://agnes.example.com/admin/issues?report=42" in text


def test_no_relative_links_without_a_public_url(monkeypatch):
    monkeypatch.setattr(n, "_issue_reporting_page_available", lambda: True)
    text = n.build_text(_row(screenshot_path="x.png"), public_base_url="")
    card = n.build_google_chat_message(_row(screenshot_path="x.png"), public_base_url="")
    assert "/admin/issues" not in text and "/screenshot" not in text
    assert "agnes admin issue show 42" in text
    assert "buttonList" not in str(card)


def test_no_screenshot_line_without_screenshot():
    assert "Screenshot:" not in n.build_text(_row(screenshot_path=None), public_base_url="https://x")


def test_unconfigured_webhook_is_a_noop(monkeypatch):
    monkeypatch.delenv("AGNES_ISSUES_WEBHOOK_URL", raising=False)
    monkeypatch.setattr(n, "_config_value", lambda: "")
    called = []
    monkeypatch.setattr(n, "post_webhook", lambda url, payload, **kw: called.append(url) or True)
    assert n.notify_issue_filed(_row(), public_base_url="https://x") is False
    assert called == []


def test_posts_text_payload_and_reports_delivery(monkeypatch):
    monkeypatch.setenv("AGNES_ISSUES_WEBHOOK_URL", "https://hooks.example.com/abc")
    seen = {}
    monkeypatch.setattr(n, "post_webhook", lambda url, payload, **kw: seen.update(url=url, payload=payload) or True)
    assert n.notify_issue_filed(_row(), public_base_url="https://x") is True
    assert seen["url"] == "https://hooks.example.com/abc" and set(seen["payload"]) == {"text"}


def test_env_beats_config(monkeypatch):
    monkeypatch.setenv("AGNES_ISSUES_WEBHOOK_URL", "https://env.example.com/h")
    monkeypatch.setattr(n, "_config_value", lambda: "https://cfg.example.com/h")
    assert n.issues_webhook_url() == "https://env.example.com/h"


def test_google_chat_gets_a_card_with_a_signed_screenshot_button(monkeypatch):
    from urllib.parse import urlsplit

    from app.services import issue_file_links

    monkeypatch.setenv("AGNES_ISSUES_WEBHOOK_URL", "https://chat.googleapis.com/v1/spaces/S1/messages?key=k&token=t")
    monkeypatch.setattr("app.instance_config.get_public_url", lambda: "https://agnes.example.com")
    monkeypatch.setattr(n, "_issue_reporting_page_available", lambda: True)
    seen = {}
    monkeypatch.setattr(n, "post_webhook", lambda url, payload, **kw: seen.update(payload=payload) or True)

    row = _row(body="<a href='https://evil.example'>click</a> & more")
    assert n.notify_issue_filed(row, public_base_url="https://agnes.example.com") is True

    payload = seen["payload"]
    assert payload["text"] == "New issue #42 from analyst@example.com"
    card = payload["cardsV2"][0]["card"]
    assert card["header"]["title"] == "#42 Tables render raw while streaming"
    widgets = card["sections"][0]["widgets"]
    assert widgets[0]["textParagraph"]["text"] == "&lt;a href='https://evil.example'&gt;click&lt;/a&gt; &amp; more"
    buttons = {
        b["text"]: b["onClick"]["openLink"]["url"]
        for w in widgets
        if "buttonList" in w
        for b in w["buttonList"]["buttons"]
    }
    assert buttons["Open in Agnes (admin)"] == "https://agnes.example.com/admin/issues?report=42"
    shot = urlsplit(buttons["Screenshot"])
    assert shot.netloc == "agnes.example.com"
    prefix, issue_id, expires, signature = shot.path.rsplit("/", 3)
    assert (prefix, issue_id) == (issue_file_links.SCREENSHOT_LINK_PATH_PREFIX, "iss_abc")
    assert issue_file_links.verify_screenshot(issue_id, expires, signature)
    assert not issue_file_links.verify("iss_abc", "screenshot", expires, signature)
