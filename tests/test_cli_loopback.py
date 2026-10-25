"""Integration tests for the CLI loopback listener (cli/lib/loopback.py).

These exercise the real ephemeral-port HTTP server by faking
``webbrowser.open`` to fire the callback the way a browser redirect would.
"""

import threading
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from cli.lib import loopback

SERVER = "http://server.test"
_STATE = object()


def _make_fake_open(*callbacks, delay=0.1):
    def fake_open(url):
        q = parse_qs(urlparse(url).query)
        port = int(q["port"][0])
        real_state = q["state"][0]

        def hit():
            for params in callbacks:
                resolved = [(k, real_state if v is _STATE else v) for k, v in params]
                try:
                    httpx.get(f"http://127.0.0.1:{port}/callback", params=resolved, timeout=5)
                except Exception:
                    pass

        threading.Timer(delay, hit).start()
        return True

    return fake_open


def _callback(*, code="abc123", state=_STATE, iss=SERVER):
    params = []
    if state is not None:
        params.append(("state", state))
    if code is not None:
        params.append(("code", code))
    if iss is not None:
        params.append(("iss", iss))
    return params


def test_captures_code_and_a_verifier_matching_the_challenge_in_the_start_url(monkeypatch):
    seen = {}

    def fake_open(url):
        seen["query"] = parse_qs(urlparse(url).query)
        return _make_fake_open(_callback())(url)

    monkeypatch.setattr(loopback.webbrowser, "open", fake_open)
    captured = loopback.capture_code_via_browser(SERVER, timeout=5)
    assert captured.code == "abc123"
    assert seen["query"]["code_challenge_method"] == ["S256"]
    assert seen["query"]["code_challenge"] == [loopback.code_challenge_for(captured.code_verifier)]
    assert "code_verifier" not in seen["query"]


def test_issuer_is_compared_after_canonicalisation(monkeypatch):
    monkeypatch.setattr(loopback.webbrowser, "open", _make_fake_open(_callback(iss="HTTP://Server.Test:80/")))
    assert loopback.capture_code_via_browser(SERVER + "/", timeout=5).code == "abc123"


@pytest.mark.parametrize("iss", [None, "", "http://evil.test", "HTTP://Evil.Test:80/", "https://server.test"])
def test_missing_or_different_issuer_is_rejected_before_any_exchange(monkeypatch, iss):
    monkeypatch.setattr(loopback.webbrowser, "open", _make_fake_open(_callback(iss=iss)))
    with pytest.raises(RuntimeError, match="--server") as exc:
        loopback.capture_code_via_browser(SERVER, timeout=5)
    if iss:
        assert iss not in str(exc.value)
        assert loopback.canonical_server_url(iss) not in str(exc.value)
        assert "evil" not in str(exc.value).lower()


def test_wrong_state_is_ignored_and_the_listener_keeps_waiting(monkeypatch):
    monkeypatch.setattr(
        loopback.webbrowser,
        "open",
        _make_fake_open(_callback(code="forged", state="WRONG-STATE"), _callback(code="genuine")),
    )
    assert loopback.capture_code_via_browser(SERVER, timeout=5).code == "genuine"


def test_duplicated_parameters_are_rejected_and_the_listener_keeps_waiting(monkeypatch):
    duplicated = [*_callback(code="forged-1"), ("code", "forged-2")]
    monkeypatch.setattr(loopback.webbrowser, "open", _make_fake_open(duplicated, _callback(code="genuine")))
    assert loopback.capture_code_via_browser(SERVER, timeout=5).code == "genuine"


def test_missing_code_raises(monkeypatch):
    monkeypatch.setattr(loopback.webbrowser, "open", _make_fake_open(_callback(code=None)))
    with pytest.raises(RuntimeError):
        loopback.capture_code_via_browser(SERVER, timeout=5)


def test_timeout_raises(monkeypatch):
    # Browser "opens" but never calls back.
    monkeypatch.setattr(loopback.webbrowser, "open", lambda url: True)
    with pytest.raises(TimeoutError):
        loopback.capture_code_via_browser("http://server.test", timeout=0.5)


def test_url_is_printed_even_when_open_claims_success(monkeypatch, capsys):
    """`webbrowser.open()` returning True is not evidence a browser appeared.

    The macOS backend returns `not rc` from the `osascript` pipe, so it
    reports True whenever osascript merely dispatched. Gating the printed URL
    on that value hid it in precisely the case where the user needs it — no
    browser on screen and a silent wait to the timeout. The URL must be on
    screen for every run, and it must be the complete one: the bare
    `/cli/auth/start` cannot finish the flow because the callback needs the
    loopback `port` and the `state`.
    """
    monkeypatch.setattr(loopback.webbrowser, "open", lambda url: True)
    with pytest.raises(TimeoutError):
        loopback.capture_code_via_browser("http://server.test", timeout=0.5)

    out = capsys.readouterr().out
    assert "Open this URL in your browser to continue:" in out
    printed = [ln.strip() for ln in out.splitlines() if "/cli/auth/start" in ln]
    assert printed, f"the sign-in URL was never printed; got:\n{out}"
    q = parse_qs(urlparse(printed[0]).query)
    assert q.get("port") and q["port"][0].isdigit()
    assert q.get("state")
    # A browser that reported success must not also claim it failed to launch.
    assert "could not launch a browser automatically" not in out


def test_no_browser_mode_still_prints_the_url(monkeypatch, capsys):
    """`--no-browser` never calls `webbrowser.open`, and the URL is the whole
    point of that mode."""

    def _must_not_open(url):  # pragma: no cover - must never be called
        raise AssertionError("open_browser=False must not launch a browser")

    monkeypatch.setattr(loopback.webbrowser, "open", _must_not_open)
    with pytest.raises(TimeoutError):
        loopback.capture_code_via_browser("http://server.test", open_browser=False, timeout=0.5)

    out = capsys.readouterr().out
    assert "/cli/auth/start" in out
    # Nothing tried to launch, so the launch-failure hint would be misleading.
    assert "could not launch a browser automatically" not in out
