"""Tests for the CLI auto-update check (cli/update_check.py)."""
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    # Point CLI at a fake server so get_server_url() returns something stable.
    monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
    # `agnes onboard` / `agnes update` set AGNES_NO_UPDATE_CHECK=1 in their
    # own process on purpose, so any test that ran either command in-process
    # earlier on this xdist worker leaves `check()` short-circuiting. Start
    # every test here from the switch's absence rather than from whatever
    # the worker inherited.
    monkeypatch.delenv("AGNES_NO_UPDATE_CHECK", raising=False)
    yield tmp_path


@pytest.mark.parametrize(
    ("installed", "latest", "download_url", "expected"),
    [
        pytest.param("2.0.0", "2.0.0", "…", False, id="same_version"),
        pytest.param("2.0.0", None, None, False, id="latest_unknown"),
        pytest.param("2.0.0", "2.1.0", "…", True, id="installed_older"),
        pytest.param("2.1.0", "2.0.0", "…", False, id="installed_newer"),
        pytest.param("2.1.0", "10.0.0", "…", True, id="pep440_newer_on_server"),
        pytest.param("10.0.0", "2.1.0", "…", False, id="pep440_older_on_server"),
        pytest.param("nightly-abc", "nightly-def", "…", False, id="unparseable"),
    ],
)
def test_is_outdated(tmp_config, installed, latest, download_url, expected):
    from cli.update_check import UpdateInfo
    info = UpdateInfo(installed=installed, latest=latest, download_url=download_url)
    assert info.is_outdated() is expected


def test_format_outdated_notice_recommends_self_upgrade_when_url_present(tmp_config):
    """Even with a populated download_url, the banner must recommend
    `agnes self-upgrade` and NOT emit the version-pinned wheel URL — that
    URL 404s after a server upgrade (issue #521)."""
    from cli.update_check import UpdateInfo, format_outdated_notice
    download_url = "http://s/cli/wheel/a-2.1.0-py3-none-any.whl"
    info = UpdateInfo(installed="2.0.0", latest="2.1.0", download_url=download_url)
    msg = format_outdated_notice(info)
    assert "agnes self-upgrade" in msg
    assert "uv tool install" not in msg
    assert "/cli/wheel/" not in msg
    assert download_url not in msg


class TestRootCallbackIntegration:
    """The root callback must not crash a command when the probe fails, and
    on version drift must kick off a detached background `agnes update`
    (no interactive prompt, no banner)."""

    def _info(self):
        from cli.update_check import UpdateInfo
        return UpdateInfo(
            installed="2.0.0",
            latest="2.1.0",
            download_url="http://server.test:8000/cli/wheel/x.whl",
        )

    def test_no_spawn_for_maintenance_command(self, tmp_config, monkeypatch):
        """The root callback fires BEFORE subcommand dispatch, so it must not
        spawn an update when the command itself is update-family — otherwise
        `agnes update` would recursively spawn itself."""
        from cli.main import _maybe_warn_outdated

        monkeypatch.delenv("AGNES_NO_UPDATE_CHECK", raising=False)
        monkeypatch.setattr("sys.argv", ["agnes", "update", "--quiet"])
        with patch("cli.update_check.check", return_value=self._info()), \
             patch("cli.main._spawn_background_update") as spawn:
            _maybe_warn_outdated()
        spawn.assert_not_called()

    def test_spawn_dedupes_per_version(self, tmp_config):
        """The per-version marker limits spawns to one per distinct server
        version. A freshly-installed binary only goes current NEXT session, so
        `is_outdated()` stays true all session — without this guard every
        command would spawn a detached update (process storm). Popen is patched
        so no real process starts; the assertion is on the spawn count + the
        marker the function persists across calls."""
        from cli.main import _spawn_background_update

        with patch("subprocess.Popen") as popen:
            _spawn_background_update("2.1.0")
            _spawn_background_update("2.1.0")  # same version → no second spawn
            assert popen.call_count == 1
            _spawn_background_update("2.2.0")  # new version → spawns again
            assert popen.call_count == 2

    def test_spawn_background_update_child_contract(self, tmp_config):
        """The detached child is the non-recursive `agnes update --quiet`:
        argv ends with `update --quiet`, env carries AGNES_NO_UPDATE_CHECK=1 so
        it can't re-trigger detection, and stdio is fully detached. Popen is
        patched so no real process starts."""
        import subprocess

        from cli.main import _spawn_background_update

        with patch("subprocess.Popen") as popen:
            _spawn_background_update("3.0.0")

        assert popen.call_count == 1
        argv = popen.call_args.args[0]
        kwargs = popen.call_args.kwargs
        assert argv[-2:] == ["update", "--quiet"]
        assert kwargs["env"]["AGNES_NO_UPDATE_CHECK"] == "1"
        assert kwargs["stdin"] is subprocess.DEVNULL
        assert kwargs["stdout"] is subprocess.DEVNULL
        assert kwargs["stderr"] is subprocess.DEVNULL


# --- stamped versions without `packaging` ------------------------------------
#
# CI stamps a PEP 440 LOCAL segment onto every published wheel
# (`0.101.0+2026.09.124`, see scripts/ci/stamp_build_version.py). The preferred
# path uses packaging.version.Version, but the fallback has to be right too:
# it used to int() every dot-separated part, which raises on the "+" and
# returned False — so on any install without `packaging`, EVERY stamped
# version compared as "not newer" and the CLI silently stopped upgrading. That
# is the exact failure the stamp exists to prevent.


class TestFallbackHandlesStampedVersions:
    """Exercises the no-`packaging` path directly, via the key function the
    fallback uses, so these hold regardless of what is installed here."""

    def _lt(self, a: str, b: str) -> bool:
        from cli.update_check import _fallback_key

        ka, kb = _fallback_key(a), _fallback_key(b)
        assert ka is not None and kb is not None, f"unparseable: {a!r} {b!r}"
        return ka < kb

    def test_a_pre_stamp_install_sees_the_first_stamped_build(self):
        assert self._lt("0.101.0", "0.101.0+2026.09.1")

    def test_the_next_build_is_an_upgrade(self):
        assert self._lt("0.101.0+2026.09.100", "0.101.0+2026.09.101")

    def test_the_month_outranks_a_reset_counter(self):
        assert self._lt("0.101.0+2026.09.500", "0.101.0+2026.10.1")

    def test_a_release_cut_outranks_every_build_before_it(self):
        assert self._lt("0.101.0+2026.09.999", "0.102.0")

    def test_a_server_rollback_is_not_an_upgrade(self):
        assert not self._lt("0.101.0+2026.09.101", "0.101.0+2026.09.100")

    def test_the_same_build_is_not_an_upgrade(self):
        assert not self._lt("0.101.0+2026.09.100", "0.101.0+2026.09.100")

    def test_an_unparseable_version_is_refused_rather_than_guessed(self):
        from cli.update_check import _fallback_key, _version_lt

        assert _fallback_key("unknown") is None
        assert _fallback_key("0.101.0+abc") is None  # non-numeric local part
        # and the public function degrades to "no upgrade", never a downgrade
        assert _version_lt("unknown", "0.101.0+2026.09.1") is False


@pytest.fixture
def cli_server(monkeypatch):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"version": "9999.0.0", "download_url_path": "/cli/wheel/x.whl"}).encode()
            self.send_response(200 if self.path == "/cli/latest" else 404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setenv("AGNES_SERVER", url)
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    yield url
    server.shutdown()


def _version_json(*args):
    import json

    from cli.main import app
    from tests._cli import CliRunner

    result = CliRunner().invoke(app, ["version", "--json", *args])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_version_asks_the_server_past_a_fresh_cache(tmp_config, cli_server):
    import json
    import time

    from cli.update_check import _installed_version

    installed = _installed_version()
    (tmp_config / "update_check.json").write_text(
        json.dumps({"installed": installed, "server_url": cli_server, "latest": installed, "checked_at": time.time()}),
        encoding="utf-8",
    )
    report = _version_json()
    assert report["server_reachable"] is True
    assert report["latest"] == "9999.0.0"
    assert report["outdated"] is True


def test_version_still_answers_when_the_server_is_unreachable(tmp_config, monkeypatch):
    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:9")
    report = _version_json()
    assert report["server_reachable"] is False
    assert report["latest"] is None
    assert report["installed"]
