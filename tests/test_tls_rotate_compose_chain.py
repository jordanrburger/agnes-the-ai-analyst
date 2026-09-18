"""The daily TLS rotator must not invent its own docker-compose overlay chain.

`scripts/ops/agnes-tls-rotate.sh` recreates the stack itself
(`docker compose ... --profile tls up -d`) whenever a new certificate lands
while Caddy is not running — the designed bring-up path on a corp-PKI VM,
where the boot script leaves the tls profile inactive until certs exist.

It used to do that from a hardcoded four-file chain
(`base:prod:host-mount:tls`), which omitted BOTH postgres overlays and every
deploy-layer overlay. On a Postgres-backed instance the recreate therefore
dropped `DATABASE_URL` from `app`/`scheduler` (the overlay is the only source
of it on a self-hosted install — `config/.env.template` ships it commented
out), and on an m-tier VM it dropped `docker-compose.mtier.yml`, whose
`profiles: ["standalone"]` is the only thing keeping the monolithic `app` and
`scheduler` from starting alongside the role-split replicas.

The chain now comes from the one shared resolver every other host script uses
(`scripts/ops/agnes-compose-file.sh`), reconciled against `/opt/agnes/.env`
exactly as `agnes-auto-upgrade.sh` does it — so the resolver owns the
managed overlays and the deploy layer keeps its own.

Both halves are pinned here: the real shipped block is executed against a
stubbed `docker`, and a repo-wide static guard stops any `scripts/ops/`
script from growing a second chain.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

OPS = Path("scripts/ops")
ROTATE = OPS / "agnes-tls-rotate.sh"
RESOLVER = OPS / "agnes-compose-file.sh"

POSTGRES_OVERLAYS = ("docker-compose.postgres.yml", "docker-compose.postgres-host-mount.yml")

_BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(_BASH is None, reason="bash not available")


# ---------------------------------------------------------------------------
# The shipped block, executed
# ---------------------------------------------------------------------------


def _compose_block() -> str:
    """Return the rotator's real `if [ "$CHANGED" -eq 1 ]` block, verbatim."""
    text = ROTATE.read_text()
    marker = 'if [ "$CHANGED" -eq 1 ]; then'
    assert marker in text, f"{ROTATE} no longer has the CHANGED branch this test drives"
    return text[text.index(marker) :]


def _stub_docker(bin_dir: Path, log: Path, running_services: str = "") -> None:
    """A `docker` that records COMPOSE_FILE + argv instead of touching a daemon.

    `ps` prints `running_services`, which is what decides whether the block
    takes the SIGUSR1 reload path or the `up -d` recreate path.
    """
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "docker"
    stub.write_text(
        "#!/bin/sh\n"
        f'printf "COMPOSE_FILE=%s\\nARGV=%s\\n" "$COMPOSE_FILE" "$*" >> "{log}"\n'
        'case "$*" in\n'
        f"  *' ps '*) printf '%s' '{running_services}' ;;\n"
        "esac\n"
        "exit 0\n"
    )
    stub.chmod(0o755)


def _run_block(
    tmp_path: Path,
    *,
    backend: str | None,
    env_compose_file: str = "",
    running_services: str = "",
) -> tuple[subprocess.CompletedProcess, list[dict[str, str]]]:
    compose_dir = tmp_path / "opt-agnes"
    state_dir = tmp_path / "state"
    (compose_dir / "scripts" / "ops").mkdir(parents=True)
    (state_dir / "certs").mkdir(parents=True)

    # agnes_tls_active's three inputs, so the resolved chain ends with the tls
    # overlay exactly as it would on a VM whose certs just rotated.
    (compose_dir / "Caddyfile").write_text(":443\n")
    (state_dir / "certs" / "fullchain.pem").write_text("cert\n")
    (state_dir / "certs" / "privkey.pem").write_text("key\n")
    if backend is not None:
        (state_dir / "instance.yaml").write_text(f"database:\n  backend: {backend}\n")

    shutil.copy(RESOLVER, compose_dir / "scripts" / "ops" / RESOLVER.name)

    block = _compose_block().replace("/opt/agnes", str(compose_dir))

    log = tmp_path / "docker.log"
    bin_dir = tmp_path / "bin"
    _stub_docker(bin_dir, log, running_services)

    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    prog = (
        "set -euo pipefail\n"
        "CHANGED=1\n"
        f'STATE_DIR="{state_dir}"\n'
        f'COMPOSE_FILE="{env_compose_file}"\n'
        f"{block}\n"
    )
    result = subprocess.run([_BASH, "-c", prog], capture_output=True, text=True, env=env, timeout=60)

    calls: list[dict[str, str]] = []
    if log.exists():
        lines = log.read_text().splitlines()
        for i in range(0, len(lines) - 1, 2):
            calls.append(
                {
                    "compose_file": lines[i].removeprefix("COMPOSE_FILE="),
                    "argv": lines[i + 1].removeprefix("ARGV="),
                }
            )
    return result, calls


def test_recreate_on_a_postgres_instance_carries_both_postgres_overlays(tmp_path):
    """The bug: `up -d` from a chain with no postgres overlay recreates `app`
    without DATABASE_URL and without the `postgres` service."""
    result, calls = _run_block(tmp_path, backend="side_car")

    assert result.returncode == 0, result.stderr
    up = [c for c in calls if "up -d" in c["argv"]]
    assert up, f"expected the recreate path to run `up -d`; calls={calls} stderr={result.stderr}"
    for overlay in POSTGRES_OVERLAYS:
        assert overlay in up[0]["compose_file"], (
            f"{overlay} missing from the rotator's chain on a Postgres-backed instance: "
            f"{up[0]['compose_file']}"
        )


def test_reload_on_a_postgres_instance_carries_both_postgres_overlays(tmp_path):
    """The SIGUSR1 path resolves the same chain — a `ps`/`kill` scoped to a
    chain the instance does not run is how the two paths drift apart."""
    result, calls = _run_block(tmp_path, backend="side_car", running_services="caddy\n")

    assert result.returncode == 0, result.stderr
    assert not any("up -d" in c["argv"] for c in calls), f"expected the reload path, got {calls}"
    kill = [c for c in calls if "kill" in c["argv"]]
    assert kill, f"expected `kill -s SIGUSR1 caddy`; calls={calls}"
    for overlay in POSTGRES_OVERLAYS:
        assert overlay in kill[0]["compose_file"]


def test_postgres_host_mount_loads_after_both_of_its_prerequisites(tmp_path):
    """Order is load-bearing: the bridge overlay restates services defined in
    docker-compose.postgres.yml and must come after docker-compose.host-mount.yml."""
    _result, calls = _run_block(tmp_path, backend="side_car")
    chain = calls[0]["compose_file"].split(":")

    assert chain.index("docker-compose.postgres-host-mount.yml") > chain.index("docker-compose.postgres.yml")
    assert chain.index("docker-compose.postgres-host-mount.yml") > chain.index("docker-compose.host-mount.yml")


def test_a_duckdb_instance_gets_no_postgres_overlay(tmp_path):
    """The resolver answers from the instance's own state, not by always
    appending — a DuckDB instance must not grow a side-car on a cert rotation."""
    _result, calls = _run_block(tmp_path, backend="duckdb")

    for overlay in POSTGRES_OVERLAYS:
        assert overlay not in calls[0]["compose_file"]


def test_deploy_layer_overlays_from_env_survive_the_recreate(tmp_path):
    """docker-compose.mtier.yml gates the monolithic `app`/`scheduler` behind
    the `standalone` profile. Dropping it starts both alongside the running
    role-split replicas — two schedulers against one instance."""
    _result, calls = _run_block(
        tmp_path,
        backend="side_car",
        env_compose_file=(
            "docker-compose.yml:docker-compose.prod.yml:docker-compose.postgres.yml"
            ":docker-compose.host-mount.yml:docker-compose.postgres-host-mount.yml"
            ":docker-compose.mtier.yml:docker-compose.dispatcher.yml"
        ),
    )

    chain = calls[0]["compose_file"]
    assert "docker-compose.mtier.yml" in chain
    assert "docker-compose.dispatcher.yml" in chain


def test_a_missing_resolver_leaves_the_stack_alone(tmp_path):
    """No fallback chain: an unresolvable overlay set stops the run instead of
    recreating the stack from a guess."""
    compose_dir = tmp_path / "opt-agnes"
    state_dir = tmp_path / "state"
    compose_dir.mkdir()
    state_dir.mkdir()

    log = tmp_path / "docker.log"
    bin_dir = tmp_path / "bin"
    _stub_docker(bin_dir, log)
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"

    block = _compose_block().replace("/opt/agnes", str(compose_dir))
    prog = f'set -euo pipefail\nCHANGED=1\nSTATE_DIR="{state_dir}"\nCOMPOSE_FILE=""\n{block}\n'
    result = subprocess.run([_BASH, "-c", prog], capture_output=True, text=True, env=env, timeout=60)

    assert result.returncode != 0
    assert "agnes-compose-file.sh" in result.stderr
    assert not log.exists(), "no docker command may run once the chain is unknown"


# ---------------------------------------------------------------------------
# Static guards
# ---------------------------------------------------------------------------


def test_the_rotator_sources_the_shared_resolver_and_reconciles(tmp_path):
    body = ROTATE.read_text()
    assert "/opt/agnes/scripts/ops/agnes-compose-file.sh" in body
    assert "agnes_resolve_compose_file" in body
    assert "agnes_compose_file_reconcile" in body, (
        "reconcile, not substitute — the resolver has no opinion about the "
        "deploy layer's own overlays (dispatcher / mtier / kai-agent)"
    )
    assert "--profile tls" in body


@pytest.mark.parametrize("script", sorted(p.name for p in OPS.glob("*.sh")))
def test_no_ops_script_builds_its_own_compose_chain(script):
    """One resolver, one chain. A local `-f docker-compose...` list is how the
    rotator ended up recreating a Postgres instance without its database."""
    body = (OPS / script).read_text()
    offenders = [
        line.strip()
        for line in body.splitlines()
        if re.search(r"(?<!\w)-f\s+docker-compose[\w.-]*\.yml", line)
    ]
    assert not offenders, (
        f"{script} assembles its own docker-compose overlay chain: {offenders}. "
        "Source scripts/ops/agnes-compose-file.sh and call "
        "agnes_resolve_compose_file + agnes_compose_file_reconcile instead."
    )
