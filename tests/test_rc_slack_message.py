from __future__ import annotations

import importlib.util
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sl = _load("rc_slack_message_under_test", "scripts/rc/slack_message.py")

WEBHOOK = "https://hooks.slack.com/services/T000/B000/not-a-real-secret"


class FakeResponse(io.BytesIO):
    def __init__(self, status=200):
        super().__init__(b"ok")
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_escape_and_link():
    assert sl.escape("a < b & c > d") == "a &lt; b &amp; c &gt; d"
    assert sl.link("https://x.example/run?a=1|2", "run <1>") == "<https://x.example/run?a=1%7C2|run &lt;1&gt;>"
    assert sl.link("", "plain") == "plain"


def test_message_caps_sections_and_blocks():
    payload = sl.message("fallback", ["x" * 5000, "", *["y"] * 60], colour=None)
    assert payload["text"] == "fallback"
    [attachment] = payload["attachments"]
    assert "color" not in attachment
    assert len(attachment["blocks"]) == sl.BLOCK_LIMIT
    assert len(attachment["blocks"][0]["text"]["text"]) == sl.SECTION_LIMIT


def test_message_puts_coloured_fields_first_and_caps_them():
    payload = sl.message("fb", ["body"], colour="#E01E5A", fields=["z" * 2500, *[sl.field("A<", "1")] * 12])
    assert set(payload) == {"text", "attachments"}
    [attachment] = payload["attachments"]
    assert attachment["color"] == "#E01E5A"
    assert attachment["fallback"] == "fb"
    fields = attachment["blocks"][0]["fields"]
    assert len(fields) == sl.FIELD_COUNT_LIMIT
    assert len(fields[0]["text"]) == sl.FIELD_LIMIT
    assert fields[1] == {"type": "mrkdwn", "text": "*A&lt;*\n1"}
    assert attachment["blocks"][1]["text"]["text"] == "body"


@pytest.mark.parametrize("colour", ["red", "#E01E5", "#E01E5AA", "E01E5A", "#GGGGGG"])
def test_message_refuses_a_colour_that_is_not_hex(colour):
    with pytest.raises(ValueError, match="#RRGGBB"):
        sl.message("fb", ["body"], colour=colour)


def test_post_sends_json():
    sent = []

    def opener(request, timeout_s):
        sent.append((request.full_url, request.get_method(), json.loads(request.data), timeout_s))
        return FakeResponse()

    sl.post(WEBHOOK, {"text": "hi"}, 12, opener)
    assert sent == [(WEBHOOK, "POST", {"text": "hi"}, 12)]


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.HTTPError(WEBHOOK, 403, "Forbidden", {}, None),
        urllib.error.URLError(f"cannot reach {WEBHOOK}"),
    ],
)
def test_post_errors_never_carry_the_webhook(error):
    def opener(request, timeout_s):
        raise error

    with pytest.raises(sl.SlackError) as caught:
        sl.post(WEBHOOK, {"text": "hi"}, 1, opener)
    assert "not-a-real-secret" not in str(caught.value)
    assert caught.value.__cause__ is None


def test_post_refuses_non_https():
    with pytest.raises(sl.SlackError, match="https"):
        sl.post("http://hooks.example.com", {}, 1)


def test_post_refuses_an_error_status():
    with pytest.raises(sl.SlackError, match="500"):
        sl.post(WEBHOOK, {}, 1, lambda request, timeout_s: FakeResponse(500))


def test_cli_without_a_webhook_fails_and_names_the_variable(tmp_path, monkeypatch, capsys):
    payload = tmp_path / "p.json"
    payload.write_text("{}")
    monkeypatch.delenv("HOOK", raising=False)
    assert sl.main(["--payload", str(payload), "--webhook-env", "HOOK", "--timeout-s", "1"]) == sl.EXIT_FAILED
    assert "HOOK is not set" in capsys.readouterr().out


def test_cli_sends(tmp_path, monkeypatch, capsys):
    payload = tmp_path / "p.json"
    payload.write_text('{"text": "hi"}')
    monkeypatch.setenv("HOOK", WEBHOOK)
    sent = []
    monkeypatch.setattr(sl, "post", lambda url, data, timeout_s: sent.append((url, data, timeout_s)))
    assert sl.main(["--payload", str(payload), "--webhook-env", "HOOK", "--timeout-s", "3"]) == sl.EXIT_OK
    assert sent == [(WEBHOOK, {"text": "hi"}, 3.0)]
    assert "not-a-real-secret" not in capsys.readouterr().out
