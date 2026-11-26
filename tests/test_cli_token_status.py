"""Tests for cli/token_status.py — proactive PAT re-mint nudge (#477).

Design decision (Option 3, no new server primitives): the CLI decodes the
locally-stored PAT's `exp` claim (HS256 JWTs are client-decodable without
the signing secret) and nudges the analyst to re-run `agnes auth login`
when the stored token is inside the renewal window. No refresh-token
grant, no TTL change to the 90-day PAT.

Covers: exp-claim parsing (valid / garbage / missing), the renewal window
+ `AGNES_TOKEN_RENEW_DAYS` env override (incl. `0` disables), the
once-per-day marker, and the `agnes auth whoami` / `agnes update` report
surfacing.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import jwt as pyjwt
import pytest

from cli import token_status as ts
from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


def _make_token(*, exp: datetime | None = None, email: str = "alice@example.com", **extra) -> str:
    payload = {"email": email, **extra}
    if exp is not None:
        payload["exp"] = int(exp.timestamp())
    return pyjwt.encode(payload, "unused-secret", algorithm="HS256")


@pytest.fixture(autouse=True)
def _tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_TOKEN_RENEW_DAYS", raising=False)
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    yield tmp_path


# --- decode_expiry / days_remaining -----------------------------------------


def test_decode_expiry_valid_token():
    exp = datetime(2030, 1, 1, tzinfo=timezone.utc)
    token = _make_token(exp=exp)
    assert ts.decode_expiry(token) == exp


def test_decode_expiry_garbage_token_returns_none():
    assert ts.decode_expiry("not-a-jwt-at-all") is None


def test_decode_expiry_missing_exp_claim_returns_none():
    token = _make_token(exp=None)  # no exp claim at all
    assert ts.decode_expiry(token) is None


def test_days_remaining_computes_from_now():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    token = _make_token(exp=now + timedelta(days=5))
    left = ts.days_remaining(token, now=now)
    assert left is not None
    assert 4.9 < left < 5.1


def test_days_remaining_negative_when_expired():
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    token = _make_token(exp=now - timedelta(days=2))
    left = ts.days_remaining(token, now=now)
    assert left is not None
    assert left < 0


def test_days_remaining_none_when_expiry_unknown():
    token = _make_token(exp=None)
    assert ts.days_remaining(token) is None


# --- get_renew_days ----------------------------------------------------------


def test_get_renew_days_default_is_seven(monkeypatch):
    monkeypatch.delenv("AGNES_TOKEN_RENEW_DAYS", raising=False)
    assert ts.get_renew_days() == 7


def test_get_renew_days_reads_env(monkeypatch):
    monkeypatch.setenv("AGNES_TOKEN_RENEW_DAYS", "14")
    assert ts.get_renew_days() == 14


def test_get_renew_days_zero_disables(monkeypatch):
    monkeypatch.setenv("AGNES_TOKEN_RENEW_DAYS", "0")
    assert ts.get_renew_days() == 0


def test_get_renew_days_garbage_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("AGNES_TOKEN_RENEW_DAYS", "not-a-number")
    assert ts.get_renew_days() == 7


# --- maybe_print_nudge --------------------------------------------------------


def test_nudge_fires_inside_window(monkeypatch, tmp_path):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    token = _make_token(exp=now + timedelta(days=3))
    monkeypatch.setattr(ts, "get_token", lambda: token)

    fired = ts.maybe_print_nudge(now=now)
    assert fired is True


def test_nudge_prints_expected_text(monkeypatch, capsys):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    token = _make_token(exp=now + timedelta(days=3))
    monkeypatch.setattr(ts, "get_token", lambda: token)

    ts.maybe_print_nudge(now=now)
    captured = capsys.readouterr()
    assert "expires in 3 day" in captured.err
    assert "agnes auth login" in captured.err


def test_nudge_states_minutes_for_a_token_under_a_day(monkeypatch, capsys):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    token = _make_token(exp=now + timedelta(seconds=90))
    monkeypatch.setattr(ts, "get_token", lambda: token)

    ts.maybe_print_nudge(now=now)
    assert "expires in 1 minute" in capsys.readouterr().err
    assert "(1 minute)" in ts.format_status_line(token, now=now)


def test_nudge_silent_outside_window(monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    token = _make_token(exp=now + timedelta(days=30))
    monkeypatch.setattr(ts, "get_token", lambda: token)

    assert ts.maybe_print_nudge(now=now) is False


def test_nudge_silent_when_no_token(monkeypatch):
    monkeypatch.setattr(ts, "get_token", lambda: None)
    assert ts.maybe_print_nudge() is False


def test_nudge_silent_when_expiry_unknown(monkeypatch):
    token = _make_token(exp=None)
    monkeypatch.setattr(ts, "get_token", lambda: token)
    assert ts.maybe_print_nudge() is False


def test_nudge_disabled_via_env_zero(monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    token = _make_token(exp=now + timedelta(days=1))
    monkeypatch.setattr(ts, "get_token", lambda: token)
    monkeypatch.setenv("AGNES_TOKEN_RENEW_DAYS", "0")

    assert ts.maybe_print_nudge(now=now) is False


def test_nudge_respects_once_per_day_marker(monkeypatch):
    now = datetime(2026, 1, 1, 8, tzinfo=timezone.utc)
    token = _make_token(exp=now + timedelta(days=3))
    monkeypatch.setattr(ts, "get_token", lambda: token)

    assert ts.maybe_print_nudge(now=now) is True
    # Same day, different hour — must stay silent.
    later_same_day = now + timedelta(hours=6)
    assert ts.maybe_print_nudge(now=later_same_day) is False
    # Next day — re-arms.
    next_day = now + timedelta(days=1, hours=1)
    assert ts.maybe_print_nudge(now=next_day) is True


def test_nudge_marker_file_persists_last_nudge_date(monkeypatch, tmp_path):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    token = _make_token(exp=now + timedelta(days=1))
    monkeypatch.setattr(ts, "get_token", lambda: token)

    ts.maybe_print_nudge(now=now)
    marker = tmp_path / "token_nudge_state.json"
    assert marker.exists()
    data = json.loads(marker.read_text(encoding="utf-8"))
    assert data["last_nudge_date"] == "2026-01-01"


def test_nudge_never_raises_on_garbage_state(monkeypatch, tmp_path):
    marker = tmp_path / "token_nudge_state.json"
    marker.write_text("not json {", encoding="utf-8")
    monkeypatch.setattr(ts, "get_token", lambda: _make_token(exp=datetime.now(timezone.utc) + timedelta(days=1)))
    assert ts.maybe_print_nudge() is True
    assert json.loads(marker.read_text(encoding="utf-8")) == {"last_nudge_date": ts._today_utc()}


# --- format_status_line (used by `agnes auth whoami` / `agnes update`) -------


def test_format_status_line_valid_token():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    token = _make_token(exp=now + timedelta(days=10))
    line = ts.format_status_line(token, now=now)
    assert "2026-01-11" in line
    assert "10 day" in line


def test_format_status_line_expired_token():
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    token = _make_token(exp=now - timedelta(days=2))
    line = ts.format_status_line(token, now=now)
    assert "expired" in line


def test_format_status_line_unknown_expiry():
    token = _make_token(exp=None)
    line = ts.format_status_line(token)
    assert "unknown" in line


# --- root-callback wiring (cli/main.py) --------------------------------------


def test_root_callback_prints_nudge_on_non_quiet_command(monkeypatch, tmp_path):
    real_now = datetime.now(timezone.utc)
    token = _make_token(exp=real_now + timedelta(days=2))
    monkeypatch.setattr("cli.token_status.get_token", lambda: token)
    monkeypatch.setattr("sys.argv", ["agnes", "catalog", "--help"])

    result = runner.invoke(app, ["catalog", "--help"])
    assert "expires in" in result.stderr
    assert "agnes auth login" in result.stderr


def test_root_callback_silent_under_quiet(monkeypatch, tmp_path):
    real_now = datetime.now(timezone.utc)
    token = _make_token(exp=real_now + timedelta(days=2))
    monkeypatch.setattr("cli.token_status.get_token", lambda: token)
    monkeypatch.setattr("sys.argv", ["agnes", "pull", "--quiet"])

    result = runner.invoke(app, ["pull", "--quiet"])
    assert "expires in" not in (result.stderr or "")


def test_nudge_for_service_account_names_admin_mint_not_login():
    token = _make_token(exp=datetime.now(timezone.utc) + timedelta(days=2), email="nightly-publisher@service.local")
    msg = ts.format_nudge(2.0, service_account=ts.service_account_slug(token))
    assert "agnes admin service-account token nightly-publisher" in msg
    assert "agnes auth login" not in msg


def test_nudge_for_person_keeps_login_hint():
    token = _make_token(exp=datetime.now(timezone.utc) + timedelta(days=2))
    assert ts.service_account_slug(token) is None
    assert "agnes auth login" in ts.format_nudge(2.0, service_account=ts.service_account_slug(token))
    assert "agnes auth login" in ts.format_nudge(-1.0)


def test_service_account_slug_none_on_garbage():
    assert ts.service_account_slug("not-a-jwt") is None
    assert ts.service_account_slug("") is None
    assert ts.service_account_slug(None) is None


def test_root_callback_nudge_for_service_account_token(monkeypatch):
    token = _make_token(exp=datetime.now(timezone.utc) + timedelta(days=2), email="bot@service.local")
    monkeypatch.setattr("cli.token_status.get_token", lambda: token)
    monkeypatch.setattr("sys.argv", ["agnes", "catalog", "--help"])
    result = runner.invoke(app, ["catalog", "--help"])
    assert "agnes admin service-account token bot" in result.stderr
    assert "agnes auth login" not in result.stderr


@pytest.mark.parametrize("detail", ["Invalid or expired token", "Token revoked", "Token expired"])
def test_classify_401_service_account_gets_admin_hint(monkeypatch, detail):
    from cli.auth_errors import classify_401

    token = _make_token(email="bot@service.local")
    monkeypatch.setattr("cli.config.get_token", lambda: token)
    msg = str(classify_401({"detail": detail}))
    assert "agnes admin service-account token bot --name" in msg
    assert "agnes auth login" not in msg


def test_classify_401_person_keeps_login_hint(monkeypatch):
    from cli.auth_errors import classify_401

    token = _make_token()
    monkeypatch.setattr("cli.config.get_token", lambda: token)
    assert "agnes auth login" in str(classify_401({"detail": "Invalid or expired token"}))


def _bearer_request(token):
    import httpx

    return httpx.Request("GET", "http://example.test/x", headers={"Authorization": f"Bearer {token}"})


def test_classify_401_follows_the_sent_token_not_the_configured_one(monkeypatch):
    from cli.auth_errors import classify_401

    person = _make_token()
    bot = _make_token(email="bot@service.local")
    monkeypatch.setattr("cli.config.get_token", lambda: person)
    msg = str(classify_401({"detail": "Invalid or expired token"}, request=_bearer_request(bot)))
    assert "agnes admin service-account token bot" in msg
    assert "agnes auth login" not in msg


def test_classify_401_person_sent_token_wins_over_configured_service_account(monkeypatch):
    from cli.auth_errors import classify_401

    person = _make_token()
    bot = _make_token(email="bot@service.local")
    monkeypatch.setattr("cli.config.get_token", lambda: bot)
    msg = str(classify_401({"detail": "Invalid or expired token"}, request=_bearer_request(person)))
    assert "agnes auth login" in msg
    assert "agnes admin service-account token" not in msg


def test_raise_for_status_uses_the_response_request_token(monkeypatch):
    import httpx

    from cli.auth_errors import CredentialExpired
    from cli.v2_client import _raise_for_status

    person = _make_token()
    bot = _make_token(email="bot@service.local")
    monkeypatch.setattr("cli.config.get_token", lambda: person)
    r = httpx.Response(401, json={"detail": "Invalid or expired token"}, request=_bearer_request(bot))
    with pytest.raises(CredentialExpired) as exc:
        _raise_for_status(r)
    assert "agnes admin service-account token bot" in str(exc.value)


def test_buffered_stream_401_uses_the_original_request_token(monkeypatch, tmp_path):
    import contextlib

    import httpx

    from cli import v2_client
    from cli.auth_errors import CredentialExpired

    person = _make_token()
    bot = _make_token(email="bot@service.local")
    monkeypatch.setattr("cli.config.get_token", lambda: person)
    monkeypatch.setattr(v2_client, "_headers", lambda: {})
    response = httpx.Response(401, json={"detail": "Invalid or expired token"}, request=_bearer_request(bot))

    @contextlib.contextmanager
    def fake_stream(*args, **kwargs):
        yield response

    monkeypatch.setattr(v2_client.httpx, "stream", fake_stream)
    with pytest.raises(CredentialExpired) as exc:
        v2_client.api_get_stream("/x", str(tmp_path / "out"))
    assert "agnes admin service-account token bot" in str(exc.value)


def test_token_create_401_follows_the_sent_token(monkeypatch):
    import httpx

    bot = _make_token(email="bot@service.local")
    monkeypatch.setattr("cli.config.get_token", lambda: _make_token())
    response = httpx.Response(401, json={"detail": "Invalid or expired token"}, request=_bearer_request(bot))
    monkeypatch.setattr("cli.commands.tokens.api_post", lambda *a, **k: response)
    result = runner.invoke(app, ["auth", "token", "create", "--name", "x"])
    assert "agnes admin service-account token bot" in result.output + (result.stderr or "")
