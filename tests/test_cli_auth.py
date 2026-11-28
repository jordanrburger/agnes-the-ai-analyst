"""Tests for agnes auth login/logout/whoami commands."""

import json
from datetime import UTC
from unittest.mock import MagicMock, patch

import httpx
import pytest

from cli.lib.loopback import CapturedLogin
from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path / "local"))
    # `agnes auth login` exports the resolved server into os.environ, which
    # outlives the invocation — so without this every test after one that signs
    # in would inherit a server it never asked for, and a missing-server case
    # would pass for the wrong reason in a full-file run while failing in
    # isolation. Tests that need one set it explicitly.
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "local").mkdir()
    yield tmp_path


def _cap(code="c"):
    return CapturedLogin(code=code, code_verifier="v" * 43)


def _make_response(status_code=200, json_data=None, text=""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data or {}
    resp.text = text
    return resp


class TestAuthLogin:
    def test_login_browser_success(self, monkeypatch):
        """Default browser flow: capture a code, exchange it, save the token."""
        monkeypatch.setenv("AGNES_SERVER", "https://example.test")
        exch = _make_response(
            200,
            {
                "token": "tok123",
                "email": "alice@example.com",
                "expires_at": "2026-09-01 00:00:00+00:00",
            },
        )
        with patch("cli.lib.loopback.capture_code_via_browser", return_value=_cap("code-xyz")):
            with patch("cli.commands.auth._post_exchange", return_value=exch) as mock_post:
                with patch("cli.commands.auth.save_token") as mock_save:
                    result = runner.invoke(app, ["auth", "login", "--no-browser"])
        assert result.exit_code == 0, result.output
        assert "alice@example.com" in result.output
        mock_save.assert_called_once_with("tok123", "alice@example.com")
        assert mock_post.call_args[0][0] == "https://example.test"
        body = mock_post.call_args[0][1]
        assert body["code"] == "code-xyz"
        assert body["code_verifier"] == "v" * 43

    def test_login_refuses_a_configured_plaintext_remote_server(self, monkeypatch):
        monkeypatch.setenv("AGNES_SERVER", "http://example.test")
        with patch("cli.lib.loopback.capture_code_via_browser") as mock_capture:
            with patch("cli.commands.auth._post_exchange") as mock_post:
                result = runner.invoke(app, ["auth", "login", "--no-browser"])
        assert result.exit_code == 1
        assert "https" in result.output
        mock_capture.assert_not_called()
        mock_post.assert_not_called()

    def test_login_browser_timeout_prints_manual_hint(self, monkeypatch):
        """A timeout exits 1 and points the user at the manual import path."""
        monkeypatch.setenv("AGNES_SERVER", "https://example.test")
        with patch(
            "cli.lib.loopback.capture_code_via_browser",
            side_effect=TimeoutError("no callback"),
        ):
            result = runner.invoke(app, ["auth", "login", "--no-browser"])
        assert result.exit_code == 1
        assert "timed out" in result.output.lower()
        assert "import-token" in result.output

    def test_login_server_too_old(self, monkeypatch):
        """A 404 from /cli/auth/exchange means the server predates this flow."""
        monkeypatch.setenv("AGNES_SERVER", "https://example.test")
        exch = _make_response(404, {"detail": "Not Found"})
        with patch("cli.lib.loopback.capture_code_via_browser", return_value=_cap("c")):
            with patch("cli.commands.auth._post_exchange", return_value=exch):
                result = runner.invoke(app, ["auth", "login", "--no-browser"])
        assert result.exit_code == 1
        assert "doesn't support browser login" in result.output

    def test_login_password_mode(self, monkeypatch):
        """--password keeps the terminal-only email+password path."""
        monkeypatch.setenv("AGNES_SERVER", "https://example.test")
        session = _make_response(200, {"access_token": "sessionJWT", "email": "bob@example.com"})
        pat = _make_response(201, {"id": "pat-1", "token": "patJWT"})
        with patch("cli.commands.auth.api_post", side_effect=[session, pat]) as mock_post:
            with patch("cli.commands.auth.save_token") as mock_save:
                result = runner.invoke(
                    app,
                    ["auth", "login", "--password"],
                    input="bob@example.com\nhunter2\n",
                )
        assert result.exit_code == 0, result.output
        mock_save.assert_called_once_with("patJWT", "bob@example.com")
        login_call, mint_call = mock_post.call_args_list
        assert login_call[0][0] == "/auth/token"
        assert login_call[1]["json"] == {"email": "bob@example.com", "password": "hunter2"}
        assert mint_call[0][0] == "/auth/tokens"
        assert mint_call[1]["headers"] == {"Authorization": "Bearer sessionJWT"}
        assert mint_call[1]["json"]["expires_in_days"] == 30
        assert mint_call[1]["json"]["surface"] == "stack"

    def test_login_password_mode_fails_when_no_personal_token_is_minted(self, monkeypatch):
        monkeypatch.setenv("AGNES_SERVER", "https://example.test")
        session = _make_response(200, {"access_token": "sessionJWT", "email": "bob@example.com"})
        refused = _make_response(403, {"detail": "interactive_session_required"})
        with (
            patch("cli.commands.auth.api_post", side_effect=[session, refused]),
            patch("cli.commands.auth.save_token") as mock_save,
        ):
            result = runner.invoke(
                app,
                ["auth", "login", "--password"],
                input="bob@example.com\nhunter2\n",
            )
        assert result.exit_code == 1
        mock_save.assert_not_called()
        assert "could not create a personal access token" in result.output

    def test_login_password_mode_invalid_credentials(self, monkeypatch):
        """Bad password creds exit with error under --password."""
        monkeypatch.setenv("AGNES_SERVER", "https://example.test")
        mock_resp = _make_response(401, {"detail": "Invalid credentials"})
        with patch("cli.commands.auth.api_post", return_value=mock_resp):
            result = runner.invoke(
                app,
                ["auth", "login", "--password"],
                input="bad@example.com\nnope\n",
            )
        assert result.exit_code == 1
        assert "Login failed" in result.output

    def test_login_refuses_when_no_server_is_configured(self, monkeypatch):
        """No --server, no AGNES_SERVER, no saved config -> refuse.

        The old behavior fell through to `get_server_url()`'s
        `http://localhost:8000` default and opened a browser there, so the
        only symptom a user saw was "localhost refused to connect" — with no
        hint that the server was never configured.
        """
        monkeypatch.delenv("AGNES_SERVER", raising=False)
        with patch("cli.lib.loopback.capture_code_via_browser") as mock_capture:
            result = runner.invoke(app, ["auth", "login", "--no-browser"])
        assert result.exit_code == 1
        assert "--server" in result.output
        # localhost may only appear as the explicit local-dev hint — never as a
        # server this command silently went and opened.
        assert "Opening http://localhost:8000" not in result.output
        mock_capture.assert_not_called()

    def test_login_password_refuses_when_no_server_is_configured(self, monkeypatch):
        """The --password path is gated by the same gate, before any prompt."""
        monkeypatch.delenv("AGNES_SERVER", raising=False)
        with patch("cli.commands.auth.api_post") as mock_post:
            result = runner.invoke(
                app,
                ["auth", "login", "--password"],
                input="a@example.com\nhunter2\n",
            )
        assert result.exit_code == 1
        assert "--server" in result.output
        # Refused before asking for credentials, not after.
        assert "Email" not in result.output
        mock_post.assert_not_called()

    def test_login_with_server_flag_persists_server_to_config_yaml(self, tmp_path, monkeypatch):
        """`--server` must be persisted, like `agnes auth import-token` does.

        Without this, the very next command (`agnes auth whoami`, `agnes pull`,
        even this command's own manual-fallback hint) resolved back to the
        localhost default, because login only exported AGNES_SERVER in-process.
        Also asserts the URL is normalized (trailing slash stripped).
        """
        monkeypatch.delenv("AGNES_SERVER", raising=False)
        exch = _make_response(200, {"token": "tok", "email": "a@example.com", "expires_at": None})
        with patch("cli.lib.loopback.capture_code_via_browser", return_value=_cap("c")):
            with patch("cli.commands.auth._post_exchange", return_value=exch):
                with patch("cli.commands.auth.save_token"):
                    result = runner.invoke(
                        app,
                        ["auth", "login", "--server", "https://agnes.example.com/", "--no-browser"],
                    )
        assert result.exit_code == 0, result.output

        import yaml

        config_file = tmp_path / "config" / "config.yaml"
        assert config_file.exists(), "config.yaml must be written when --server is passed"
        assert yaml.safe_load(config_file.read_text()).get("server") == "https://agnes.example.com"

    @pytest.mark.parametrize(
        "server",
        [
            "http://agnes.example.com",
            "https://user:pw@agnes.example.com",
            "https://agnes.example.com/?next=x",
            "https://agnes.example.com/#frag",
            "ftp://agnes.example.com",
            "agnes.example.com",
        ],
    )
    def test_login_refuses_unsafe_server_addresses(self, server):
        with patch("cli.lib.loopback.capture_code_via_browser") as mock_capture:
            result = runner.invoke(app, ["auth", "login", "--server", server, "--no-browser"])
        assert result.exit_code == 1
        assert "Invalid --server" in result.output
        mock_capture.assert_not_called()

    def test_login_accepts_http_only_for_loopback_hosts(self):
        exch = _make_response(200, {"token": "tok", "email": "a@example.com", "expires_at": None})
        with patch("cli.lib.loopback.capture_code_via_browser", return_value=_cap("c")):
            with patch("cli.commands.auth._post_exchange", return_value=exch):
                with patch("cli.commands.auth.save_token"):
                    result = runner.invoke(app, ["auth", "login", "--server", "http://localhost:8000", "--no-browser"])
        assert result.exit_code == 0, result.output

    def test_login_does_not_persist_server_when_login_fails(self, tmp_path, monkeypatch):
        """A --server that never signed in must not become the saved default.

        `agnes auth import-token` persists before verifying; here a typo'd host
        would otherwise stick around as the server every later command resolves.
        """
        monkeypatch.delenv("AGNES_SERVER", raising=False)
        with patch(
            "cli.lib.loopback.capture_code_via_browser",
            side_effect=TimeoutError("no callback"),
        ):
            result = runner.invoke(
                app,
                ["auth", "login", "--server", "https://typo.example.com", "--no-browser"],
            )
        assert result.exit_code == 1
        assert not (tmp_path / "config" / "config.yaml").exists()
        # The failed run still points its own fallback hint at the right host.
        assert "https://typo.example.com/settings/api" in result.output

    def test_login_password_persists_server_after_success(self, tmp_path, monkeypatch):
        """The --password path persists too — one behavior on both doors."""
        monkeypatch.delenv("AGNES_SERVER", raising=False)
        session = _make_response(200, {"access_token": "tokP", "email": "bob@example.com"})
        pat = _make_response(201, {"id": "pat-1", "token": "patJWT"})
        with patch("cli.commands.auth.api_post", side_effect=[session, pat]), patch("cli.commands.auth.save_token"):
            result = runner.invoke(
                app,
                ["auth", "login", "--password", "--server", "https://pw.example.com"],
                input="bob@example.com\nhunter2\n",
            )
        assert result.exit_code == 0, result.output

        import yaml

        cfg = yaml.safe_load((tmp_path / "config" / "config.yaml").read_text())
        assert cfg.get("server") == "https://pw.example.com"

    def test_login_accepts_server_from_saved_config(self, tmp_path, monkeypatch):
        """A server already in config.yaml is enough — the gate must not
        demand --server on every login."""
        monkeypatch.delenv("AGNES_SERVER", raising=False)
        (tmp_path / "config" / "config.yaml").write_text("server: https://saved.example.com\n")
        exch = _make_response(200, {"token": "tok", "email": "a@example.com", "expires_at": None})
        with patch("cli.lib.loopback.capture_code_via_browser", return_value=_cap("c")) as mock_capture:
            with patch("cli.commands.auth._post_exchange", return_value=exch):
                with patch("cli.commands.auth.save_token"):
                    result = runner.invoke(app, ["auth", "login", "--no-browser"])
        assert result.exit_code == 0, result.output
        assert mock_capture.call_args[0][0] == "https://saved.example.com"


class TestLoginKeepsOtherServerProfile:
    @staticmethod
    def _signed_in_default(tmp_path):
        (tmp_path / "config" / "config.yaml").write_text("server: https://a.example.com\n")

    @staticmethod
    def _login(args, **kwargs):
        exch = _make_response(200, {"token": "tok", "email": "a@example.com", "expires_at": None})
        with patch("cli.lib.loopback.capture_code_via_browser", return_value=_cap("c")) as capture:
            with patch("cli.commands.auth._post_exchange", return_value=exch):
                result = runner.invoke(app, ["auth", "login", "--no-browser", *args], **kwargs)
        return result, capture

    def test_other_server_without_a_terminal_stops_and_names_the_profile_command(self, tmp_path):
        self._signed_in_default(tmp_path)
        result, capture = self._login(["--server", "https://agnes.b.example.org"])
        assert result.exit_code == 2, result.output
        assert "agnes --profile agnes-b-example-org auth login --server https://agnes.b.example.org" in result.output
        assert "--replace" in result.output
        capture.assert_not_called()
        assert (tmp_path / "config" / "config.yaml").read_text() == "server: https://a.example.com\n"

    def test_replace_repoints_the_active_profile(self, tmp_path):
        import yaml

        self._signed_in_default(tmp_path)
        result, _ = self._login(["--server", "https://b.example.org", "--replace"])
        assert result.exit_code == 0, result.output
        cfg = yaml.safe_load((tmp_path / "config" / "config.yaml").read_text())
        assert cfg["server"] == "https://b.example.org"

    def test_terminal_choice_one_signs_in_to_a_new_profile(self, tmp_path, monkeypatch):
        import yaml

        monkeypatch.setattr("cli.lib.login_profile.stdin_is_interactive", lambda: True)
        self._signed_in_default(tmp_path)
        result, _ = self._login(["--server", "https://b.example.org"], input="\n")
        assert result.exit_code == 0, result.output
        assert "agnes --profile b-example-org <command>" in result.output
        assert (tmp_path / "config" / "config.yaml").read_text() == "server: https://a.example.com\n"
        new_profile = tmp_path / "config" / "profiles" / "b-example-org"
        assert yaml.safe_load((new_profile / "config.yaml").read_text())["server"] == "https://b.example.org"
        assert json.loads((new_profile / "token.json").read_text())["access_token"] == "tok"

    def test_suggested_names_tell_path_instances_apart_and_stay_valid(self, tmp_path):
        from cli.profile import PROFILE_NAME_RE, suggest_profile_for

        team_a = suggest_profile_for("https://example.com/team-a").name
        team_b = suggest_profile_for("https://example.com/team-b").name
        assert team_a != team_b
        base = "a" * 32
        profiles = tmp_path / "config" / "profiles"
        for name in [base, *(f"{base[: 32 - len(str(n)) - 1]}-{n}" for n in range(2, 100))]:
            (profiles / name).mkdir(parents=True)
        crowded = suggest_profile_for(f"https://{base}.example").name
        assert PROFILE_NAME_RE.fullmatch(crowded)


class TestExchangeCliAuthCode:
    """`exchange_cli_auth_code` / `browser_login` — the shared helpers
    `agnes auth login`, `agnes onboard --setup-code` and
    `agnes init --setup-code` all funnel through, so they never duplicate
    the request shape or the storage call."""

    def test_exchange_success_persists_token_and_returns_payload(self, monkeypatch):
        from cli.commands import auth as auth_mod

        exch = _make_response(
            200,
            {"token": "tok-abc", "email": "alice@example.com", "expires_at": "2026-12-01 00:00:00+00:00"},
        )
        with patch("cli.commands.auth._post_exchange", return_value=exch) as mock_post:
            with patch("cli.commands.auth.save_token") as mock_save:
                data = auth_mod.exchange_cli_auth_code(
                    "setup-code-xyz",
                    server_url="https://agnes.example.com",
                    token_name="onboard myhost",
                )
        assert data["token"] == "tok-abc"
        assert data["email"] == "alice@example.com"
        mock_save.assert_called_once_with("tok-abc", "alice@example.com")
        assert mock_post.call_args[0] == (
            "https://agnes.example.com",
            {"code": "setup-code-xyz", "name": "onboard myhost"},
        )

    def test_exchange_sends_no_credential_and_goes_to_the_given_server(self, monkeypatch):
        import httpx

        from cli.commands import auth as auth_mod

        monkeypatch.setenv("AGNES_TOKEN", "env-secret")
        monkeypatch.setenv("AGNES_SERVER", "https://elsewhere.example.com")
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"token": "tok", "email": "a@example.com", "expires_at": "x"})

        real_client = httpx.Client
        monkeypatch.setattr(
            "cli.client.httpx.Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)
        )
        with patch("cli.commands.auth.save_token"):
            with patch("cli.client.get_token", return_value="saved-secret"):
                auth_mod.exchange_cli_auth_code(
                    "c" * 43, server_url="https://agnes.example.com/", token_name="n", code_verifier="v" * 43
                )
        assert len(seen) == 1
        assert "authorization" not in seen[0].headers
        assert seen[0].url.host == "agnes.example.com"
        assert json.loads(seen[0].content)["code_verifier"] == "v" * 43

    def test_exchange_does_not_follow_a_redirect_and_names_the_new_server(self, monkeypatch):
        import httpx

        from cli.commands import auth as auth_mod

        hits = []

        def handler(request):
            hits.append(request.url.host)
            return httpx.Response(308, headers={"Location": "https://other.example.com/cli/auth/exchange"})

        real_client = httpx.Client
        monkeypatch.setattr(
            "cli.client.httpx.Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)
        )
        with patch("cli.commands.auth.save_token") as mock_save:
            with pytest.raises(auth_mod.ExchangeCodeError) as exc_info:
                auth_mod.exchange_cli_auth_code("c" * 43, server_url="https://agnes.example.com", token_name="n")
        assert "other.example.com" in str(exc_info.value)
        assert exc_info.value.status_code is None
        assert hits == ["agnes.example.com"]
        mock_save.assert_not_called()

    def test_exchange_rejected_code_raises_with_status_code(self, monkeypatch):
        from cli.commands import auth as auth_mod

        exch = _make_response(400, {"detail": "code invalid or expired"})
        with patch("cli.commands.auth._post_exchange", return_value=exch):
            with patch("cli.commands.auth.save_token") as mock_save:
                with pytest.raises(auth_mod.ExchangeCodeError) as exc_info:
                    auth_mod.exchange_cli_auth_code("bad-code", server_url="https://agnes.example.com", token_name="n")
        assert exc_info.value.status_code == 400
        assert "invalid or expired" in str(exc_info.value)
        mock_save.assert_not_called()

    def test_exchange_connection_failure_has_no_status_code(self, monkeypatch):
        from cli.commands import auth as auth_mod

        with patch("cli.commands.auth._post_exchange", side_effect=RuntimeError("refused")):
            with pytest.raises(auth_mod.ExchangeCodeError) as exc_info:
                auth_mod.exchange_cli_auth_code("c", server_url="https://agnes.example.com", token_name="n")
        assert exc_info.value.status_code is None

    def test_browser_login_success_returns_exchange_payload(self, monkeypatch):
        from cli.commands import auth as auth_mod

        exch = _make_response(200, {"token": "tok", "email": "bob@example.com", "expires_at": None})
        with patch("cli.lib.loopback.capture_code_via_browser", return_value=_cap("code-1")):
            with patch("cli.commands.auth._post_exchange", return_value=exch):
                with patch("cli.commands.auth.save_token"):
                    data = auth_mod.browser_login("https://agnes.example.com", no_browser=True)
        assert data["email"] == "bob@example.com"

    def test_browser_login_rejected_code_exits_1(self, monkeypatch):
        import typer

        from cli.commands import auth as auth_mod

        exch = _make_response(400, {"detail": "code invalid or expired"})
        with patch("cli.lib.loopback.capture_code_via_browser", return_value=_cap("code-1")):
            with patch("cli.commands.auth._post_exchange", return_value=exch):
                with pytest.raises(typer.Exit):
                    auth_mod.browser_login("https://agnes.example.com", no_browser=True)


class TestAuthLogout:
    def test_logout(self):
        """Logout clears token and confirms."""
        with patch("cli.commands.auth.clear_token") as mock_clear:
            result = runner.invoke(app, ["auth", "logout"])
        assert result.exit_code == 0
        assert "Logged out" in result.output
        mock_clear.assert_called_once()


class TestAuthImportToken:
    def _make_jwt(self, email="alice@example.com", typ="pat"):
        import jwt as pyjwt

        return pyjwt.encode(
            {"email": email, "typ": typ, "sub": "u-1"},
            "unused",
            algorithm="HS256",
        )

    def _mock_verify(self, status_code=200, json_data=None):
        """Build a patcher for cli.commands.auth.httpx.Client that returns a canned response."""
        resp = _make_response(status_code, json_data or {})
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False
        mock_client.get.return_value = resp
        return patch("cli.commands.auth.httpx.Client", return_value=mock_client)

    def test_import_token_success_writes_canonical_format(self, tmp_path, monkeypatch):
        """Valid JWT + 200 from server -> canonical token.json on disk."""
        monkeypatch.setenv("AGNES_SERVER", "http://example.test")
        token = self._make_jwt(email="bob@example.com")

        with self._mock_verify(200):
            result = runner.invoke(app, ["auth", "import-token", "--token", token])

        assert result.exit_code == 0, result.output
        assert "bob@example.com" in result.output

        token_file = tmp_path / "config" / "token.json"
        assert token_file.exists()
        data = json.loads(token_file.read_text())
        # v19: token.json no longer carries a role label (auth derives admin
        # from group memberships server-side). It does record the server the
        # token was issued for, so `get_token()` never sends it elsewhere.
        assert data == {"access_token": token, "email": "bob@example.com", "server": "http://example.test"}

    def test_import_token_refused_before_saving_the_server(self, tmp_path):
        result = runner.invoke(app, ["auth", "import-token", "--token", "not-a-jwt", "--server", "http://example.test"])

        assert result.exit_code == 1
        assert not (tmp_path / "config" / "config.yaml").exists()

    @pytest.mark.parametrize("verify", ["rejected", "unreachable", "unreadable_config"])
    def test_import_token_failed_verification_leaves_the_profile_untouched(self, tmp_path, monkeypatch, verify):
        monkeypatch.delenv("AGNES_SERVER", raising=False)
        config_file = tmp_path / "config" / "config.yaml"
        token_file = tmp_path / "config" / "token.json"
        config_file.write_text("server: http://good.example.test\n")
        token_file.write_text(
            json.dumps({"access_token": "keep", "email": "old@example.com", "server": "http://good.example.test"})
        )

        def snapshot():
            return (config_file.is_dir() or config_file.read_text(), token_file.read_text())

        if verify == "rejected":
            patcher = self._mock_verify(401, {"detail": "Token revoked"})
        elif verify == "unreachable":
            patcher = self._mock_verify_raises(httpx.ConnectError("refused"))
        else:
            patcher = self._mock_verify(200)
            config_file.unlink()
            config_file.mkdir()
        before = snapshot()
        with patcher:
            result = runner.invoke(
                app,
                ["auth", "import-token", "--token", self._make_jwt(), "--server", "http://other.example.test"],
            )

        assert result.exit_code == 1
        assert snapshot() == before

    def test_import_token_asks_for_the_token_without_echo_when_omitted(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGNES_SERVER", "http://example.test")
        token = self._make_jwt(email="bob@example.com")

        with self._mock_verify(200):
            result = runner.invoke(app, ["auth", "import-token"], input=token + "\n")

        assert result.exit_code == 0, result.output
        assert "Token:" in result.output
        assert token not in result.output
        data = json.loads((tmp_path / "config" / "token.json").read_text())
        assert data["access_token"] == token

    def test_import_token_with_an_empty_prompt_answer_exits_1(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGNES_SERVER", "http://example.test")

        with self._mock_verify(200):
            result = runner.invoke(app, ["auth", "import-token"], input="\n")

        assert result.exit_code == 1
        assert not (tmp_path / "config" / "token.json").exists()

    def test_import_token_401_does_not_overwrite_existing(self, tmp_path, monkeypatch):
        """A 401 response aborts import and leaves the prior token file untouched."""
        monkeypatch.setenv("AGNES_SERVER", "http://example.test")
        existing = {"access_token": "keep-me", "email": "old@example.com"}
        token_file = tmp_path / "config" / "token.json"
        token_file.write_text(json.dumps(existing))

        token = self._make_jwt()
        with self._mock_verify(401, {"detail": "Token revoked"}):
            result = runner.invoke(app, ["auth", "import-token", "--token", token])

        assert result.exit_code == 1
        assert "Token rejected by server" in result.output
        assert "Token revoked" in result.output
        # Existing file must be intact.
        assert json.loads(token_file.read_text()) == existing

    @pytest.mark.parametrize("existing_config", [None, "server: [\n"])
    def test_import_token_with_server_flag_persists_server_to_config_yaml(self, tmp_path, monkeypatch, existing_config):
        """Passing --server should write `server: URL` to ~/.config/agnes/config.yaml
        so the user never has to configure the server in a separate step."""
        # No AGNES_SERVER env var — rely entirely on the --server flag for persistence.
        monkeypatch.delenv("AGNES_SERVER", raising=False)
        if existing_config is not None:
            (tmp_path / "config" / "config.yaml").write_text(existing_config)
        token = self._make_jwt(email="dave@example.com")

        with self._mock_verify(200):
            result = runner.invoke(
                app,
                [
                    "auth",
                    "import-token",
                    "--token",
                    token,
                    "--server",
                    "https://agnes.example.com",
                ],
            )
        assert result.exit_code == 0, result.output

        config_file = tmp_path / "config" / "config.yaml"
        assert config_file.exists(), "config.yaml must be written when --server is passed"
        import yaml

        cfg = yaml.safe_load(config_file.read_text())
        assert cfg.get("server") == "https://agnes.example.com"

    def test_import_token_claim_fallback_via_cli_email_override(self, tmp_path, monkeypatch):
        """Missing email claim -> refuse without --email, accept with it.
        v19 dropped the --role flag (token.json no longer carries role)."""
        import jwt as pyjwt

        monkeypatch.setenv("AGNES_SERVER", "http://example.test")
        # JWT without email claim — simulates a malformed or minimal token.
        token = pyjwt.encode({"sub": "u-1", "typ": "pat"}, "unused", algorithm="HS256")

        with self._mock_verify(200):
            fail_result = runner.invoke(app, ["auth", "import-token", "--token", token])
        assert fail_result.exit_code == 1
        assert "missing" in fail_result.output.lower()

        with self._mock_verify(200):
            ok_result = runner.invoke(
                app,
                [
                    "auth",
                    "import-token",
                    "--token",
                    token,
                    "--email",
                    "carol@example.com",
                ],
            )
        assert ok_result.exit_code == 0, ok_result.output
        token_file = tmp_path / "config" / "token.json"
        data = json.loads(token_file.read_text())
        assert data == {"access_token": token, "email": "carol@example.com", "server": "http://example.test"}

    def _mock_verify_raises(self, exc):
        """Patch cli.commands.auth.httpx.Client so the verify GET raises `exc`."""
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False
        mock_client.get.side_effect = exc
        return patch("cli.commands.auth.httpx.Client", return_value=mock_client)

    def test_import_token_5xx_proceeds_with_warning(self, tmp_path, monkeypatch):
        """A 5xx during verification is transient, not a token rejection — the
        valid PAT is still saved, with a warning (was: hard Exit(1))."""
        monkeypatch.setenv("AGNES_SERVER", "http://example.test")
        token = self._make_jwt(email="erin@example.com")

        with self._mock_verify(503):
            result = runner.invoke(app, ["auth", "import-token", "--token", token])

        assert result.exit_code == 0, result.output
        assert "could not verify" in result.output.lower()
        token_file = tmp_path / "config" / "token.json"
        assert json.loads(token_file.read_text()) == {
            "access_token": token,
            "email": "erin@example.com",
            "server": "http://example.test",
        }

    def test_import_token_read_timeout_proceeds_with_warning(self, tmp_path, monkeypatch):
        """A slow verify (read timeout) must not fail a valid PAT — save + warn."""
        import httpx

        monkeypatch.setenv("AGNES_SERVER", "http://example.test")
        token = self._make_jwt(email="frank@example.com")

        with self._mock_verify_raises(httpx.ReadTimeout("timed out")):
            result = runner.invoke(app, ["auth", "import-token", "--token", token])

        assert result.exit_code == 0, result.output
        assert "could not verify" in result.output.lower()
        token_file = tmp_path / "config" / "token.json"
        assert json.loads(token_file.read_text()) == {
            "access_token": token,
            "email": "frank@example.com",
            "server": "http://example.test",
        }

    def test_import_token_connect_error_still_aborts(self, tmp_path, monkeypatch):
        """A genuinely unreachable server (connect error) still aborts and does
        not write a token — that failure mode is unchanged."""
        import httpx

        monkeypatch.setenv("AGNES_SERVER", "http://example.test")
        token = self._make_jwt()

        with self._mock_verify_raises(httpx.ConnectError("refused")):
            result = runner.invoke(app, ["auth", "import-token", "--token", token])

        assert result.exit_code == 1
        assert "could not reach server" in result.output.lower()
        assert not (tmp_path / "config" / "token.json").exists()

    def test_import_token_verify_timeout_env_override(self, tmp_path, monkeypatch):
        """AGNES_VERIFY_TIMEOUT overrides the hard-coded verification timeout."""
        monkeypatch.setenv("AGNES_SERVER", "http://example.test")
        monkeypatch.setenv("AGNES_VERIFY_TIMEOUT", "45")
        token = self._make_jwt(email="grace@example.com")

        with self._mock_verify(200) as mock_client_cls:
            result = runner.invoke(app, ["auth", "import-token", "--token", token])

        assert result.exit_code == 0, result.output
        assert mock_client_cls.call_args.kwargs["timeout"] == 45.0


class TestAuthWhoami:
    def test_whoami_no_token(self):
        """Whoami exits when no token is stored, via the shared
        `not_signed_in` typed error (task-9 review I-3)."""
        with patch("cli.commands.auth.get_token", return_value=None):
            result = runner.invoke(app, ["auth", "whoami"])
        assert result.exit_code == 1
        assert "Not signed in" in result.output
        assert "agnes auth login" in result.output

    def test_whoami_sandbox_reports_brokered_identity(self, monkeypatch):
        """In a chat sandbox (AGNES_SESSION_ID set, no token by design) whoami
        must NOT say "Not logged in" — auth there is per-request via the
        relay/broker. It verifies the identity live via /api/me/effective-access
        and reports the brokered state, including admin capability."""
        monkeypatch.setenv("AGNES_SESSION_ID", "sess-123")
        monkeypatch.setenv("AGNES_USER_EMAIL", "admin@example.com")
        me = _make_response(200, {"is_admin": True, "items": [], "tables": []})
        with patch("cli.commands.auth.get_token", return_value=None):
            with patch("cli.client.api_get", return_value=me):
                with patch("cli.commands.auth.get_server_url", return_value="http://127.0.0.1:9/agnes-api"):
                    result = runner.invoke(app, ["auth", "whoami"])
        assert result.exit_code == 0, result.output
        assert "Not logged in" not in result.output
        assert "admin@example.com" in result.output
        assert "brokered session identity" in result.output
        assert "Admin: yes" in result.output
        # The address itself is NOT verified by this call — effective-access
        # answers is_admin + grants, never an identity — so the line must not
        # present it as confirmed. This command exists because the sandbox was
        # misinforming the agent about who it is.
        assert "(from sandbox environment)" in result.output

    def test_whoami_sandbox_non_admin(self, monkeypatch):
        monkeypatch.setenv("AGNES_SESSION_ID", "sess-123")
        monkeypatch.setenv("AGNES_USER_EMAIL", "user@example.com")
        me = _make_response(200, {"is_admin": False, "items": [], "tables": []})
        with patch("cli.commands.auth.get_token", return_value=None):
            with patch("cli.client.api_get", return_value=me):
                with patch("cli.commands.auth.get_server_url", return_value="http://127.0.0.1:9/agnes-api"):
                    result = runner.invoke(app, ["auth", "whoami"])
        assert result.exit_code == 0, result.output
        assert "Admin: no" in result.output

    def test_whoami_sandbox_server_unreachable(self, monkeypatch):
        """When the live verification fails, whoami still explains the
        brokered model (never "Not logged in") but exits non-zero."""
        monkeypatch.setenv("AGNES_SESSION_ID", "sess-123")
        monkeypatch.setenv("AGNES_USER_EMAIL", "user@example.com")
        with patch("cli.commands.auth.get_token", return_value=None):
            with patch("cli.client.api_get", side_effect=RuntimeError("relay down")):
                with patch("cli.commands.auth.get_server_url", return_value="http://127.0.0.1:9/agnes-api"):
                    result = runner.invoke(app, ["auth", "whoami"])
        assert result.exit_code == 1
        assert "Not logged in" not in result.output
        assert "brokered session identity" in result.output

    @staticmethod
    def _mock_unreachable_server():
        """task-7-review I-6: these legacy-decode tests exercise the
        OFFLINE fallback (`GET /api/me` never answers), so `_fetch_me` must
        be mocked to fail deterministically — never left to make a real,
        unmocked HTTP call to `http://localhost:8000` that only "worked" by
        luck (nothing listening there on the reviewer's/CI's machine)."""
        import httpx

        return patch("cli.commands.auth._fetch_me", side_effect=httpx.ConnectError("connection refused"))

    def test_whoami_valid_token(self):
        """Whoami decodes JWT and shows user info. v19: no role claim."""
        import jwt as pyjwt

        token = pyjwt.encode(
            {"email": "alice@example.com"},
            "secret",
            algorithm="HS256",
        )
        with patch("cli.commands.auth.get_token", return_value=token):
            with patch("cli.commands.auth.get_server_url", return_value="http://localhost:8000"):
                with self._mock_unreachable_server():
                    with patch("cli.commands.auth._fetch_external_identity", return_value=None):
                        result = runner.invoke(app, ["auth", "whoami"])
        assert result.exit_code == 0
        assert "alice@example.com" in result.output
        assert "Profile: default" in result.output

    def test_whoami_invalid_token(self):
        """Whoami with garbled token exits with error."""
        with patch("cli.commands.auth.get_token", return_value="not.a.jwt"), self._mock_unreachable_server():
            with patch("cli.commands.auth._fetch_external_identity", return_value=None):
                result = runner.invoke(app, ["auth", "whoami"])
        # May succeed or fail depending on jwt decode — either way no traceback
        assert result.exit_code in (0, 1)

    def test_whoami_shows_token_expiry(self):
        """Whoami surfaces the token's `exp` claim (#477)."""
        from datetime import datetime, timedelta

        import jwt as pyjwt

        exp = datetime.now(UTC) + timedelta(days=10)
        token = pyjwt.encode(
            {"email": "alice@example.com", "exp": int(exp.timestamp())},
            "secret",
            algorithm="HS256",
        )
        with patch("cli.commands.auth.get_token", return_value=token):
            with patch("cli.commands.auth.get_server_url", return_value="http://localhost:8000"):
                with self._mock_unreachable_server():
                    with patch("cli.commands.auth._fetch_external_identity", return_value=None):
                        result = runner.invoke(app, ["auth", "whoami"])
        assert result.exit_code == 0
        assert "Token:" in result.output
        assert "valid until" in result.output

    def test_whoami_shows_unknown_expiry_when_no_exp_claim(self):
        """Whoami degrades gracefully when the token has no `exp` claim."""
        import jwt as pyjwt

        token = pyjwt.encode({"email": "alice@example.com"}, "secret", algorithm="HS256")
        with patch("cli.commands.auth.get_token", return_value=token):
            with patch("cli.commands.auth.get_server_url", return_value="http://localhost:8000"):
                with self._mock_unreachable_server():
                    with patch("cli.commands.auth._fetch_external_identity", return_value=None):
                        result = runner.invoke(app, ["auth", "whoami"])
        assert result.exit_code == 0
        assert "expiry unknown" in result.output


def test_da_login_sends_password(monkeypatch):
    import httpx

    from cli.commands import auth as auth_mod
    from tests._cli import CliRunner

    captured = {}

    def fake_post(path, json=None, **kwargs):
        if path == "/auth/tokens":
            return httpx.Response(201, json={"id": "pat-1", "token": "patJWT"})
        captured["path"] = path
        captured["json"] = json
        return httpx.Response(
            200,
            json={
                "access_token": "tok",
                "email": "u@t",
                "role": "analyst",
                "user_id": "u1",
                "token_type": "bearer",
            },
        )

    monkeypatch.setattr(auth_mod, "api_post", fake_post, raising=False)
    monkeypatch.setenv("AGNES_SERVER", "https://example.test")

    runner = CliRunner()
    # Provide email and password via stdin (typer prompts). --password selects
    # the terminal-only path; the default flow is now browser-based.
    result = runner.invoke(auth_mod.auth_app, ["login", "--password"], input="u@t\nhunter2\n")
    assert result.exit_code == 0, result.output
    assert captured["path"] == "/auth/token"
    assert captured["json"] == {"email": "u@t", "password": "hunter2"}


def test_da_auth_token_create_calls_api(monkeypatch):
    import httpx

    from cli.commands import tokens as tok_mod
    from cli.commands.auth import auth_app
    from tests._cli import CliRunner

    captured = {}

    def fake_post(path, json=None, **kwargs):
        captured["path"] = path
        captured["json"] = json
        return httpx.Response(
            201,
            json={
                "id": "abc",
                "name": json["name"],
                "prefix": "XXXXXXXX",
                "token": "raw-token-once",
                "expires_at": None,
                "created_at": "2026-04-21T00:00:00+00:00",
            },
        )

    monkeypatch.setattr(tok_mod, "api_post", fake_post, raising=False)

    runner = CliRunner()
    result = runner.invoke(auth_app, ["token", "create", "--name", "laptop", "--ttl", "30d"])
    assert result.exit_code == 0, result.output
    assert captured["path"] == "/auth/tokens"
    assert captured["json"] == {"name": "laptop", "expires_in_days": 30, "surface": "all"}
    assert "raw-token-once" in result.output


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, 15.0),  # unset -> default
        ("", 15.0),  # empty -> default
        ("30", 30.0),  # integer string
        ("12.5", 12.5),  # float string
        ("abc", 15.0),  # non-numeric -> default (typo can't disable the timeout)
        ("0", 15.0),  # non-positive -> default
        ("-5", 15.0),  # negative -> default
    ],
)
def test_resolve_verify_timeout(raw, expected):
    from cli.commands.auth import _resolve_verify_timeout

    assert _resolve_verify_timeout(raw) == expected


def test_refresh_groups_shows_server_message_for_a_refusal(monkeypatch):
    import httpx

    message = "This account does not sign in with Google, so it has no Workspace groups to refresh."
    body = {"detail": {"error": "not_google_account", "message": message}}
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: "test-token")
    monkeypatch.setattr("cli.commands.auth.get_server_url", lambda: "http://example.test")
    monkeypatch.setattr(
        httpx.Client,
        "post",
        lambda self, url, **kw: httpx.Response(409, json=body, request=httpx.Request("POST", url)),
    )
    result = runner.invoke(app, ["auth", "refresh-groups"])
    assert result.exit_code == 1
    assert message in result.output
    assert "{'error'" not in result.output


def test_elevate_asks_with_the_sign_in_and_falls_back_when_it_expires(monkeypatch):
    from datetime import datetime, timedelta

    from cli.config import elevation_token, get_token, save_elevation, save_token

    monkeypatch.setenv("AGNES_SERVER", "https://example.test")
    save_token("signed-in", email="a@example.com")
    save_elevation("old-elevated", (datetime.now(UTC) + timedelta(minutes=10)).isoformat(), "old")
    asked_with = []
    replies = []

    def fake_post(path, **kwargs):
        asked_with.append((path, get_token(), kwargs.get("json")))
        return replies.pop(0)

    def minted(token, lifetime):
        expires = (datetime.now(UTC) + lifetime).isoformat()
        return _make_response(200, {"token": token, "expires_at": expires, "token_id": token, "surface": "all"})

    with (
        patch("cli.commands.auth.api_post", side_effect=fake_post),
        patch("cli.client.revoke_token", return_value=True) as revoke,
    ):
        replies.append(_make_response(503, {"detail": "down"}))
        failed = runner.invoke(app, ["auth", "elevate"])
        assert failed.exit_code == 1
        assert elevation_token() == "old-elevated"
        revoke.assert_not_called()

        replies.append(minted("ninety-days", timedelta(days=90)))
        older_server = runner.invoke(app, ["auth", "elevate", "--json"])
        assert older_server.exit_code == 1
        assert json.loads(older_server.output)["error"] == "elevation_unsupported"
        revoke.assert_called_once_with("ninety-days")
        assert elevation_token() == "old-elevated"

        revoke.reset_mock()

        def sign_in_changes_while_waiting(path, **kwargs):
            asked_with.append((path, get_token(), kwargs.get("json")))
            save_token("someone-else", email="b@example.com")
            return minted("crossed", timedelta(hours=1))

        with patch("cli.commands.auth.api_post", side_effect=sign_in_changes_while_waiting):
            crossed = runner.invoke(app, ["auth", "elevate", "--json"])
        assert json.loads(crossed.output)["error"] == "sign_in_changed"
        revoke.assert_any_call("crossed")
        assert (get_token(), elevation_token()) == ("someone-else", None)
        save_token("signed-in", email="a@example.com")
        save_elevation("old-elevated", (datetime.now(UTC) + timedelta(minutes=10)).isoformat(), "old")

        revoke.reset_mock()
        replies.append(minted("elevated", timedelta(hours=1)))
        result = runner.invoke(app, ["auth", "elevate"])
        assert result.exit_code == 0, result.output
        revoke.assert_called_once_with("old-elevated")

    assert [call[1:] for call in asked_with] == [("signed-in", {"ttl_minutes": 60})] * 4
    assert get_token() == "elevated"

    save_elevation("elevated", (datetime.now(UTC) - timedelta(minutes=1)).isoformat(), "t1")
    assert get_token() == "signed-in"


def test_a_revoked_elevation_falls_back_to_the_sign_in_and_a_new_login_revokes_it(monkeypatch):
    from datetime import datetime, timedelta

    from cli import client
    from cli.config import elevation_token, get_token, save_elevation, save_token

    monkeypatch.setenv("AGNES_SERVER", "https://example.test")
    save_token("signed-in", email="a@example.com")
    save_elevation("elevated", (datetime.now(UTC) + timedelta(minutes=30)).isoformat(), "t1")
    revoked = {"elevated"}
    seen = []

    def server(request):
        bearer = request.headers.get("Authorization", "").removeprefix("Bearer ")
        seen.append((request.method, request.url.path, bearer))
        if request.url.path == "/auth/token":
            return httpx.Response(401, json={"detail": "Invalid email or password"})
        if request.url.path == "/api/sheet" and bearer == "elevated":
            save_token("someone-else", email="b@example.com")
            return httpx.Response(401, json={"detail": "revoked"})
        return httpx.Response(401 if bearer in revoked else 200, json={})

    real_client = httpx.Client
    monkeypatch.setattr(
        client.httpx, "Client", lambda *a, **kw: real_client(*a, **{**kw, "transport": httpx.MockTransport(server)})
    )

    revoked.clear()
    assert client.api_post("/auth/token", json={}).status_code == 401
    assert elevation_token() == "elevated"

    revoked.add("elevated")
    seen.clear()
    assert client.api_get("/api/me").status_code == 200
    assert [bearer for _, _, bearer in seen] == ["elevated", "elevated", "signed-in"]
    assert elevation_token() is None

    save_elevation("elevated", (datetime.now(UTC) + timedelta(minutes=30)).isoformat(), "t1")
    client._close_shared_client()
    try:
        pooled = client._get_shared_client()
        assert pooled.get("/api/data/part").status_code == 401
        assert pooled.get("/api/data/part").status_code == 200
    finally:
        client._close_shared_client()
    assert elevation_token() is None

    save_elevation("elevated", (datetime.now(UTC) + timedelta(minutes=30)).isoformat(), "t1")
    seen.clear()
    assert client.api_post("/api/sheet", json={}).status_code == 401
    assert [(path, bearer) for _, path, bearer in seen if path == "/api/sheet"] == [("/api/sheet", "elevated")]
    assert get_token() == "someone-else"

    save_token("signed-in", email="a@example.com")
    save_elevation("elevated-2", (datetime.now(UTC) + timedelta(minutes=30)).isoformat(), "t2")
    with patch("cli.client.revoke_token", return_value=True) as revoke:
        save_token("new-sign-in", email="a@example.com")
    revoke.assert_called_once_with("elevated-2", server="https://example.test")
    assert get_token() == "new-sign-in"
