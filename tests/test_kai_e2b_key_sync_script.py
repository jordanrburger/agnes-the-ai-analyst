import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/ops/agnes-kai-e2b-key-sync.sh"
SEED = "HOST_MODULE=jwt\nSANDBOX_BACKEND_DEFAULT=e2b\n"
FAKE_DOCKER = """#!/bin/bash
echo "$*" >> "$FAKE_CALLS"
case "$*" in
  *"ps --services --status running"*)
    printf '%s\n' $FAKE_RUNNING
    exit 0
    ;;
  *"exec -T "*" python -m scripts.kai_e2b_key domain"*)
    case "$*" in *"exec -T $FAKE_EXEC_OK "*) ;; *) exit 1 ;; esac
    printf '%s' "$FAKE_DOMAIN"
    exit "${FAKE_DOMAIN_RC:-3}"
    ;;
  *"exec -T "*" python -m scripts.kai_e2b_key get"*)
    case "$*" in *"exec -T $FAKE_EXEC_OK "*) ;; *) exit 1 ;; esac
    echo "kai_e2b_key: fake cli diagnostics" >&2
    printf '%s' "$FAKE_KEY"
    exit "${FAKE_GET_RC:-0}"
    ;;
  *"run "*"e2b:build:prod"*)
    exit "${FAKE_BUILD_RC:-0}"
    ;;
esac
exit "${FAKE_DC_RC:-0}"
"""


@pytest.fixture
def host(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    docker = bindir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    agnes = tmp_path / "agnes"
    (agnes / "kai-agent").mkdir(parents=True)
    (agnes / ".env").write_text("COMPOSE_FILE=docker-compose.yml:docker-compose.kai-agent.yml\n")
    env_file = agnes / "kai-agent" / ".env"
    env_file.write_text(SEED)
    env_file.chmod(0o600)
    calls = tmp_path / "calls.log"
    calls.touch()

    def run(mode, key="e2b_abc", get_rc=0, **extra):
        env = {
            **os.environ,
            "PATH": f"{bindir}:{os.environ['PATH']}",
            "AGNES_DIR": str(agnes),
            "FAKE_CALLS": str(calls),
            "FAKE_KEY": key,
            "FAKE_GET_RC": str(get_rc),
            "FAKE_RUNNING": "app",
        }
        env.pop("COMPOSE_FILE", None)
        env.pop("KAI_SANDBOX_BACKEND", None)
        env.update(extra)
        env.setdefault("FAKE_EXEC_OK", (env["FAKE_RUNNING"].split() or ["none"])[0])
        return subprocess.run(["bash", str(SCRIPT), mode], env=env, capture_output=True, text=True, check=False)

    run.env_file = env_file
    run.calls = lambda: calls.read_text().splitlines()
    run.agnes = agnes
    return run


PLACEHOLDER_BLOCK = "# BEGIN agnes-vault-e2b-key\nE2B_API_KEY=not-configured\n# END agnes-vault-e2b-key\n"


def _managed_block(text):
    return text[text.index("# BEGIN agnes-vault-e2b-key") :]


def _mutating(calls):
    return [c for c in calls if " run " in f" {c} " or " up " in f" {c} "]


def test_apply_with_key_writes_block_builds_then_recreates(host):
    r = host("apply")
    assert r.returncode == 0
    text = host.env_file.read_text()
    assert text.startswith(SEED)
    assert text.endswith("# BEGIN agnes-vault-e2b-key\nE2B_API_KEY=e2b_abc\n# END agnes-vault-e2b-key\n")
    calls = host.calls()
    build = next(
        i
        for i, c in enumerate(calls)
        if "run --rm --no-deps -T -w /app/apps/kai-agent kai-agent npm run e2b:build:prod" in c
    )
    up = next(i for i, c in enumerate(calls) if "up -d --no-deps --force-recreate kai-agent" in c)
    assert build < up
    assert r.stdout == ""
    assert "e2b_abc" not in r.stderr
    assert "fake cli diagnostics" in r.stderr


def test_apply_build_failure_skips_the_recreate_and_fails(host):
    r = host("apply", key="e2b_buildfails1", FAKE_BUILD_RC="1")
    assert r.returncode == 1
    assert (
        "agnes-kai-e2b-key-sync: the E2B sandbox template build failed; the engine was not recreated "
        "— fix the cause and run apply again"
    ) in r.stderr
    assert "applied" not in r.stderr
    assert "buildfails1" not in r.stderr + r.stdout
    assert any("e2b:build:prod" in c for c in host.calls())
    assert not any(" up " in f" {c} " for c in host.calls())
    assert "E2B_API_KEY=e2b_buildfails1" in host.env_file.read_text()


def test_apply_read_error_changes_nothing(host):
    before = host.env_file.read_bytes()
    r = host("apply", key="", get_rc=1)
    assert r.returncode == 1
    assert host.env_file.read_bytes() == before
    assert _mutating(host.calls()) == []


def test_apply_without_key_writes_placeholder_block_and_recreates(host):
    r = host("apply", key="", get_rc=3)
    assert r.returncode == 0
    text = host.env_file.read_text()
    assert text.endswith(PLACEHOLDER_BLOCK)
    assert "SANDBOX_BACKEND_DEFAULT" not in _managed_block(text)
    assert "placeholder" in r.stderr
    calls = host.calls()
    assert not any(" run " in f" {c} " for c in calls)
    assert any("up -d --no-deps --force-recreate kai-agent" in c for c in calls)


def test_apply_malformed_key_is_rejected(host):
    before = host.env_file.read_bytes()
    r = host("apply", key="e2b_a\nFOO=1")
    assert r.returncode == 1
    assert host.env_file.read_bytes() == before
    assert "FOO=" not in host.env_file.read_text()
    assert _mutating(host.calls()) == []


def test_apply_skips_build_when_backend_is_not_e2b(host):
    host.env_file.write_text(SEED + "SANDBOX_BACKEND_DEFAULT=keboola\n")
    r = host("apply")
    assert r.returncode == 0
    calls = host.calls()
    assert not any(" run " in f" {c} " for c in calls)
    assert any("up -d --no-deps --force-recreate kai-agent" in c for c in calls)


def test_boot_writes_block_without_build_or_recreate(host):
    r = host("boot")
    assert r.returncode == 0
    assert "E2B_API_KEY=e2b_abc" in host.env_file.read_text()
    assert _mutating(host.calls()) == []
    assert r.stdout == ""
    assert "e2b_abc" not in r.stderr


def test_boot_read_error_writes_placeholder_block(host):
    r = host("boot", key="", get_rc=1)
    assert r.returncode == 0
    text = host.env_file.read_text()
    assert text.endswith(PLACEHOLDER_BLOCK)
    assert "SANDBOX_BACKEND_DEFAULT" not in _managed_block(text)
    assert _mutating(host.calls()) == []


def test_running_twice_replaces_the_block_and_keeps_mode(host):
    host("boot")
    host("boot")
    text = host.env_file.read_text()
    assert text.count("# BEGIN agnes-vault-e2b-key") == 1
    assert text.startswith(SEED)
    assert stat.S_IMODE(host.env_file.stat().st_mode) == 0o600


def test_boot_creates_missing_env_file_without_leftovers(host):
    host.env_file.unlink()
    r = host("boot")
    assert r.returncode == 0
    assert host.env_file.read_text() == "# BEGIN agnes-vault-e2b-key\nE2B_API_KEY=e2b_abc\n# END agnes-vault-e2b-key\n"
    assert stat.S_IMODE(host.env_file.stat().st_mode) == 0o600
    assert sorted(p.name for p in host.env_file.parent.iterdir()) == [".env"]


def test_boot_malformed_key_writes_placeholder_block(host):
    r = host("boot", key="e2b_a\nFOO=1")
    assert r.returncode == 0
    text = host.env_file.read_text()
    assert text.endswith(PLACEHOLDER_BLOCK)
    assert "FOO=" not in text
    assert "e2b_a" not in text
    assert "e2b_a" not in r.stderr


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_failed_write_leaves_no_temp_file(host):
    host.env_file.chmod(0)
    r = host("boot")
    assert r.returncode != 0
    assert [p.name for p in host.env_file.parent.iterdir() if p.name.startswith(".env.")] == []


def test_apply_with_key_and_domain_writes_both_lines(host):
    r = host("apply", FAKE_DOMAIN="e2b-juliett.dev", FAKE_DOMAIN_RC="0")
    assert r.returncode == 0
    assert host.env_file.read_text().count("E2B_DOMAIN=") == 1
    assert host.env_file.read_text().endswith(
        "# BEGIN agnes-vault-e2b-key\nE2B_API_KEY=e2b_abc\nE2B_DOMAIN=e2b-juliett.dev\n# END agnes-vault-e2b-key\n"
    )


def test_apply_without_key_keeps_the_domain(host):
    r = host("apply", key="", get_rc=3, FAKE_DOMAIN="e2b-juliett.dev", FAKE_DOMAIN_RC="0")
    assert r.returncode == 0
    assert host.env_file.read_text().endswith(
        "# BEGIN agnes-vault-e2b-key\nE2B_API_KEY=not-configured\nE2B_DOMAIN=e2b-juliett.dev\n# END agnes-vault-e2b-key\n"
    )


def test_apply_domain_read_error_changes_nothing(host):
    before = host.env_file.read_bytes()
    r = host("apply", FAKE_DOMAIN_RC="1")
    assert r.returncode == 1
    assert host.env_file.read_bytes() == before
    assert _mutating(host.calls()) == []


@pytest.mark.parametrize("domain", ["e2b.dev\nFOO=1", "evil.example.com"])
def test_apply_domain_outside_the_allowlist_is_rejected(host, domain):
    before = host.env_file.read_bytes()
    r = host("apply", FAKE_DOMAIN=domain, FAKE_DOMAIN_RC="0")
    assert r.returncode == 1
    assert host.env_file.read_bytes() == before
    assert "FOO=" not in host.env_file.read_text()
    assert _mutating(host.calls()) == []


def test_boot_domain_read_error_writes_block_without_domain(host):
    r = host("boot", FAKE_DOMAIN="e2b-juliett.dev", FAKE_DOMAIN_RC="1")
    assert r.returncode == 0
    text = host.env_file.read_text()
    assert "E2B_API_KEY=e2b_abc" in text
    assert "E2B_DOMAIN" not in text
    assert _mutating(host.calls()) == []


def test_no_domain_writes_no_domain_line(host):
    r = host("apply")
    assert r.returncode == 0
    assert "E2B_DOMAIN" not in host.env_file.read_text()


def test_apply_on_a_role_split_deployment_execs_into_api1(host):
    r = host("apply", FAKE_RUNNING="api1\nkai-agent")
    assert r.returncode == 0
    assert "E2B_API_KEY=e2b_abc" in host.env_file.read_text()
    execs = [c for c in host.calls() if " exec -T " in f" {c} "]
    assert execs and all("exec -T api1 " in c for c in execs)


def test_apply_falls_back_to_api2_when_only_it_runs(host):
    r = host("apply", FAKE_RUNNING="api2\nkai-agent")
    assert r.returncode == 0
    assert "E2B_API_KEY=e2b_abc" in host.env_file.read_text()
    execs = [c for c in host.calls() if " exec -T " in f" {c} "]
    assert execs and all("exec -T api2 " in c for c in execs)


def test_apply_reads_through_api2_when_api1_runs_but_its_cli_fails(host):
    r = host("apply", FAKE_RUNNING="api1\napi2\nkai-agent", FAKE_EXEC_OK="api2")
    assert r.returncode == 0
    assert "E2B_API_KEY=e2b_abc" in host.env_file.read_text()
    execs = [c for c in host.calls() if " exec -T " in f" {c} "]
    assert any("exec -T api1 " in c for c in execs)
    assert any("exec -T api2 " in c for c in execs)


def test_apply_ignores_a_kai_sandbox_backend_env_override(host):
    r = host("apply", KAI_SANDBOX_BACKEND="docker")
    assert r.returncode == 0
    assert any("e2b:build:prod" in c for c in host.calls())


def test_apply_without_a_running_api_service_changes_nothing(host):
    before = host.env_file.read_bytes()
    r = host("apply", FAKE_RUNNING="kai-agent")
    assert r.returncode == 1
    assert host.env_file.read_bytes() == before
    assert _mutating(host.calls()) == []


def test_boot_without_a_running_api_service_writes_placeholder_block(host):
    r = host("boot", FAKE_RUNNING="kai-agent")
    assert r.returncode == 0
    assert host.env_file.read_text().endswith(PLACEHOLDER_BLOCK)
    assert _mutating(host.calls()) == []
