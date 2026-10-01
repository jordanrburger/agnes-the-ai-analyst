from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._seed import CLEANUP_OK_STATUSES, SeedError

pytestmark = pytest.mark.remote

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_CLI_TIMEOUT_S = "AGNES_RC_CLI_TIMEOUT_S"
DEFAULT_CLI_TIMEOUT_S = 300.0
CLI_PERSONA = "analyst_a"
SCRUBBED_ENV = (
    "AGNES_TOKEN",
    "AGNES_PAT",
    "AGNES_SERVER",
    "AGNES_LOCAL_DIR",
    "AGNES_SESSION_ID",
    "AGNES_SETUP_CODE",
    "AGNES_ADMIN_TOKEN",
    "AGNES_RC_TOKEN",
)
SIGN_IN_SCRIPT = (
    "import sys\n"
    "from cli.main import main\n"
    "token = sys.stdin.readline().strip()\n"
    "sys.argv = ['agnes', 'auth', 'import-token', '--token', token, *sys.argv[1:]]\n"
    "main()\n"
)
ERROR_CODE_RX = re.compile(r"Error: ([a-z_]+) \(HTTP (\d+)\)")
ESTIMATE_ROWS_RX = re.compile(r"estimated_result_rows:\s+(\S+)")
ESTIMATE_BYTES_RX = re.compile(r"estimated_result_bytes:\s+(\S+)")


@dataclass
class CliResult:
    code: int
    stdout: str
    stderr: str

    @property
    def output(self) -> str:
        return self.stdout + self.stderr

    def summary(self) -> str:
        codes = sorted({f"{m.group(1)}/HTTP {m.group(2)}" for m in ERROR_CODE_RX.finditer(self.output)})
        return f"exit={self.code} error_codes={codes}"


class AgnesCli:
    def __init__(self, root: Path, base_url: str) -> None:
        self.base_url = base_url
        self.home = root / "home"
        self.cwd = root / "cwd"
        self.home.mkdir(parents=True)
        self.cwd.mkdir(parents=True)
        timeout_raw = os.environ.get(ENV_CLI_TIMEOUT_S, "").strip()
        self.timeout_s = float(timeout_raw) if timeout_raw else DEFAULT_CLI_TIMEOUT_S
        env = {k: v for k, v in os.environ.items() if k not in SCRUBBED_ENV}
        env.update(
            {
                "HOME": str(self.home),
                "USERPROFILE": str(self.home),
                "AGNES_CONFIG_DIR": str(self.home / ".config" / "agnes"),
                "AGNES_NO_UPDATE_CHECK": "1",
                "NO_COLOR": "1",
                "TERM": "dumb",
                "COLUMNS": "200",
                "PYTHONPATH": str(REPO_ROOT),
            }
        )
        self.env = env

    def run(self, *args: str, cwd: Path | None = None) -> CliResult:
        return self._execute(["-m", "cli.main", *args], cwd=cwd)

    def _execute(self, argv: list[str], *, cwd: Path | None = None, stdin: str | None = None) -> CliResult:
        completed = subprocess.run(
            [sys.executable, *argv],
            cwd=cwd or self.cwd,
            env=self.env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=self.timeout_s,
            check=False,
        )
        return CliResult(completed.returncode, completed.stdout, completed.stderr)

    def sign_in(self, token: str) -> None:
        # import-token takes the token only as --token; it goes in through stdin so it never shows in the
        # process list. Rebinding sys.argv inside the interpreter does not change the OS command line.
        result = self._execute(["-c", SIGN_IN_SCRIPT, "--server", self.base_url], stdin=token + "\n")
        assert result.code == 0, f"CLI: auth import-token must succeed; {result.summary()}"

    def token_file(self, token: str) -> Path:
        path = self.home / "pat.txt"
        path.write_text(token + "\n")
        path.chmod(0o600)
        return path


def _json(result: CliResult) -> dict:
    try:
        body = json.loads(result.stdout)
    except json.JSONDecodeError:
        pytest.fail(f"CLI: expected JSON on stdout; {result.summary()}", pytrace=False)
    assert isinstance(body, dict), f"CLI: expected a JSON object; {result.summary()}"
    return body


@pytest.fixture
def cli(tmp_path, remote_config) -> AgnesCli:
    return AgnesCli(tmp_path, remote_config.base_url)


@pytest.fixture
def signed_in_cli(cli, personas) -> AgnesCli:
    cli.sign_in(personas[CLI_PERSONA].pat)
    return cli


@pytest.fixture
def throwaway_pat(remote_config, seeder, personas, admin) -> tuple[str, str]:
    persona = personas[CLI_PERSONA]
    with RemoteClient(remote_config.base_url, persona.session_token, remote_config.http_timeout_s) as session:
        response = session.post(
            "/auth/tokens",
            json={"name": f"{remote_config.prefix}cli-revoke", "expires_in_days": remote_config.token_ttl_days},
        )
    assert response.status_code == 201, f"CLI: minting a throwaway PAT must succeed; {brief(response)}"
    body = json_or_none(response) or {}
    token_id, token = body.get("id"), body.get("token")
    assert token_id and token, "CLI: the PAT mint answered without an id or token"

    def revoke() -> None:
        deleted = admin.delete(f"/auth/admin/tokens/{token_id}")
        if deleted.status_code not in CLEANUP_OK_STATUSES:
            raise SeedError(brief(deleted))

    seeder.register_cleanup(f"CLI throwaway PAT ({token_id})", revoke)
    return token_id, token


def test_whoami_reports_the_imported_persona(signed_in_cli, personas):
    result = signed_in_cli.run("whoami", "--json")
    assert result.code == 0, f"CLI: whoami must succeed after import-token; {result.summary()}"
    body = _json(result)
    assert body.get("source") == "server", "CLI: whoami must answer from the server, not a cached decode"
    assert str(body.get("email") or "").lower() == personas[CLI_PERSONA].email, (
        "CLI: whoami must report the persona whose PAT was imported"
    )


def test_doctor_bundle_is_verified_and_redacted(signed_in_cli, personas):
    result = signed_in_cli.run("doctor", "--json")
    assert result.code == 0, f"CLI: doctor must succeed; {result.summary()}"
    leaked = personas[CLI_PERSONA].pat in result.output
    assert not leaked, "CLI: doctor output must never contain the PAT"
    auth = (_json(result).get("client") or {}).get("auth") or {}
    assert auth.get("token_present") is True, "CLI: doctor must see the imported token"
    assert auth.get("verified") is True, "CLI: doctor must report the token as accepted by the server"


def test_init_then_pull_builds_a_workspace(cli, personas, seeded_tables, remote_config):
    token_file = cli.token_file(personas[CLI_PERSONA].pat)
    workspace = cli.cwd / "ws"
    init = cli.run(
        "init",
        "--server-url",
        remote_config.base_url,
        "--token-file",
        str(token_file),
        "--workspace",
        str(workspace),
        "--no-shortcut",
        "--skip-materialize",
        "--no-trust-marketplace-host",
    )
    assert init.code == 0, f"CLI: init must succeed in an empty directory; {init.summary()}"
    leaked = personas[CLI_PERSONA].pat in init.output
    assert not leaked, "CLI: init output must never contain the PAT"
    assert (workspace / ".claude" / "settings.json").is_file(), "CLI: init must write the workspace hooks"
    pull = cli.run("pull", "--json", "--workspace", str(workspace), cwd=workspace)
    assert pull.code == 0, f"CLI: pull must succeed in the initialised workspace; {pull.summary()}"
    body = _json(pull)
    assert not body.get("errors"), f"CLI: pull must report no errors, got {len(body.get('errors') or [])}"
    assert Path(str(body.get("workspace"))).resolve() == workspace.resolve(), (
        "CLI: pull must target the workspace it was pointed at"
    )


def test_catalog_lists_granted_tables_only(signed_in_cli, seeded_tables):
    result = signed_in_cli.run("catalog", "--json")
    assert result.code == 0, f"CLI: catalog must succeed; {result.summary()}"
    listed = {str(t.get("id")) for t in _json(result).get("tables") or [] if isinstance(t, dict)}
    has_granted = seeded_tables.granted in listed
    has_ungranted = seeded_tables.ungranted in listed
    has_private = seeded_tables.private_hr in listed
    assert has_granted, "CLI: catalog must list the table granted through the data package"
    assert not has_ungranted, "CLI: catalog must not list an un-granted table"
    assert not has_private, "CLI: catalog must not list a private collection's table"


def test_snapshot_estimate_answers_for_a_granted_table(signed_in_cli, seeded_tables):
    result = signed_in_cli.run("snapshot", "create", seeded_tables.granted, "--estimate")
    assert result.code == 0, f"CLI: snapshot create --estimate must succeed; {result.summary()}"
    assert f"Estimate for {seeded_tables.granted}" in result.stdout, "CLI: the estimate must name the table"


def test_snapshot_estimate_does_not_print_zero_for_an_unknown_estimate(signed_in_cli, seeded_tables, analyst_a):
    api = analyst_a.post("/api/v2/scan/estimate", json={"table_id": seeded_tables.granted})
    assert api.status_code == 200, f"CLI: the scan estimate API must answer; {brief(api)}"
    estimate = json_or_none(api) or {}
    result = signed_in_cli.run("snapshot", "create", seeded_tables.granted, "--estimate")
    assert result.code == 0, f"CLI: snapshot create --estimate must succeed; {result.summary()}"
    for field_name, pattern in (
        ("estimated_result_rows", ESTIMATE_ROWS_RX),
        ("estimated_result_bytes", ESTIMATE_BYTES_RX),
    ):
        match = pattern.search(result.stdout)
        assert match, f"CLI: the estimate must print {field_name}"
        if estimate.get(field_name) is None:
            assert match.group(1) != "0", (
                f"CLI: {field_name} is unknown (null) on the server but the CLI prints 0 (C6-006)"
            )


def test_pull_outside_a_workspace_names_the_problem(signed_in_cli):
    result = signed_in_cli.run("pull")
    assert result.code != 0, f"CLI: pull outside a workspace must fail; {result.summary()}"
    hints_init = "agnes init" in result.output
    raw_code = "partial_state" in result.output or "(HTTP 0)" in result.output
    assert hints_init, "CLI: the error must tell the user to run agnes init"
    assert not raw_code, f"CLI: a missing workspace must not surface as a raw error code (C6-008); {result.summary()}"


def test_whoami_with_a_revoked_token_says_rejected(cli, throwaway_pat, admin):
    token_id, token = throwaway_pat
    cli.sign_in(token)
    revoked = admin.delete(f"/auth/admin/tokens/{token_id}")
    assert revoked.status_code in (200, 204), f"CLI: revoking the throwaway PAT must succeed; {brief(revoked)}"
    result = cli.run("whoami", "--json")
    assert result.code != 0, f"CLI: whoami with a revoked token must fail; {result.summary()}"
    code = _json(result).get("error")
    assert code == "credential_rejected", (
        f"CLI: whoami must report a revoked token as rejected, got error={code!r} (C6-004)"
    )
