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


def _env_get_helper() -> str:
    """Return the script's real `_env_get`, which the block calls for the
    profile signals — imitating it here would test the imitation."""
    lines = ROTATE.read_text().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("_env_get()"))
    end = next(i for i in range(start + 1, len(lines)) if lines[i].rstrip() == "}")
    return "\n".join(lines[start : end + 1])


def _stub_docker(
    bin_dir: Path,
    log: Path,
    running_services: str = "",
    fail_up_when_chain_has: str = "",
) -> None:
    """A `docker` that records COMPOSE_FILE + argv instead of touching a daemon.

    `ps` prints `running_services`, which is what decides whether the block
    takes the SIGUSR1 reload path or the `up -d` recreate path.
    `fail_up_when_chain_has` makes an `up -d` exit non-zero when COMPOSE_FILE
    carries that overlay — how a failing one-shot migrator looks from here.
    """
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "docker"
    stub.write_text(
        "#!/bin/sh\n"
        f'printf "COMPOSE_FILE=%s\\nARGV=%s\\n" "$COMPOSE_FILE" "$*" >> "{log}"\n'
        'case "$*" in\n'
        f"  *' ps '*) printf '%s' '{running_services}' ;;\n"
        f'  *"up -d"*) [ -n "{fail_up_when_chain_has}" ] && case "$COMPOSE_FILE" in\n'
        f'      *"{fail_up_when_chain_has}"*) exit 1 ;;\n'
        "    esac ;;\n"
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
    replicas: str = "",
    fail_up_when_chain_has: str = "",
    env_file: str = "",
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
    (compose_dir / ".env").write_text(env_file)

    helper = _env_get_helper().replace("/opt/agnes", str(compose_dir))
    block = _compose_block().replace("/opt/agnes", str(compose_dir))

    log = tmp_path / "docker.log"
    bin_dir = tmp_path / "bin"
    _stub_docker(bin_dir, log, running_services, fail_up_when_chain_has)

    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    prog = (
        "set -euo pipefail\n"
        f"{helper}\n"
        "CHANGED=1\n"
        f'STATE_DIR="{state_dir}"\n'
        f'COMPOSE_FILE="{env_compose_file}"\n'
        f'EXTRACTION_WORKER_REPLICAS="{replicas}"\n'
        # Exactly the script's own header assignment — pinned by
        # test_the_header_reads_the_configured_profiles below so this
        # harness cannot drift from it.
        'COMPOSE_PROFILES="$(_env_get COMPOSE_PROFILES)"\n'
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
    """The resolver owns the managed overlays; whatever else the deploy layer
    put in .env is state this script cannot know about and must not drop."""
    _result, calls = _run_block(
        tmp_path,
        backend="side_car",
        env_compose_file=(
            "docker-compose.yml:docker-compose.prod.yml:docker-compose.postgres.yml"
            ":docker-compose.host-mount.yml:docker-compose.postgres-host-mount.yml"
            ":docker-compose.dispatcher.yml:docker-compose.kai-agent.yml"
        ),
    )

    chain = calls[0]["compose_file"]
    assert "docker-compose.dispatcher.yml" in chain
    assert "docker-compose.kai-agent.yml" in chain


def test_a_role_split_chain_is_left_alone(tmp_path):
    """docker-compose.mtier.yml puts `app` behind the `standalone` profile
    while base `caddy` still declares `depends_on: app`, so a tls-profile
    project over that chain is not a valid compose project at all — and TLS
    there is terminated upstream anyway (deploy/caddy/Caddyfile.mtier serves a
    plain :8080). Touching the base caddy service is neither possible nor
    wanted; the pre-fix chain instead started the monolith next to the
    role-split replicas."""
    result, calls = _run_block(
        tmp_path,
        backend="side_car",
        env_compose_file=(
            "docker-compose.yml:docker-compose.prod.yml:docker-compose.postgres.yml"
            ":docker-compose.host-mount.yml:docker-compose.postgres-host-mount.yml"
            ":docker-compose.mtier.yml"
        ),
    )

    assert result.returncode == 0, result.stderr
    assert calls == [], f"no docker command may run on a role-split chain, got {calls}"


def _profiles(argv: str) -> list[str]:
    """The --profile values in a recorded docker argv, in order."""
    parts = argv.split()
    return [parts[i + 1] for i, tok in enumerate(parts) if tok == "--profile" and i + 1 < len(parts)]


def test_the_tls_profile_is_always_passed(tmp_path):
    _result, calls = _run_block(tmp_path, backend="side_car")
    assert "tls" in _profiles(calls[0]["argv"])


def test_configured_compose_profiles_become_flags(tmp_path):
    """Docker compose ignores COMPOSE_PROFILES the moment ANY --profile flag
    is present, and this block always passes one — so a profile configured in
    .env has to be converted, or it is silently dropped."""
    _result, calls = _run_block(
        tmp_path, backend="side_car", env_file="COMPOSE_PROFILES=custom-one,custom-two\n"
    )

    assert _profiles(calls[0]["argv"]) == ["custom-one", "custom-two", "tls"]


def test_a_configured_tls_profile_is_not_passed_twice(tmp_path):
    _result, calls = _run_block(tmp_path, backend="side_car", env_file="COMPOSE_PROFILES=tls\n")
    assert _profiles(calls[0]["argv"]).count("tls") == 1


@pytest.mark.parametrize(
    "env_file",
    [
        "AGNES_DATA_APPS_ENABLED=true\n",
        "AGNES_CHAT_PROVIDER=docker\n",
        "KAI_SANDBOX_GATEWAY_KEY=some-key\n",
    ],
    ids=["data-apps", "chat-docker", "kai-sandbox-gateway"],
)
def test_every_apps_runner_consumer_keeps_the_sidecar_up(tmp_path, env_file):
    """Three independent consumers of the one apps-runner sidecar. A recovery
    that finds Caddy and the runner both down must bring both back."""
    _result, calls = _run_block(tmp_path, backend="side_car", env_file=env_file)
    assert "apps" in _profiles(calls[0]["argv"])


def test_no_apps_profile_when_nothing_wants_the_sidecar(tmp_path):
    _result, calls = _run_block(tmp_path, backend="side_car", env_file="AGNES_DATA_APPS_ENABLED=false\n")
    assert "apps" not in _profiles(calls[0]["argv"])


def test_the_egress_profile_is_derived_from_the_configured_mode(tmp_path):
    """Allowlist mode puts chat sandboxes on a network whose only way out is
    the proxy behind this profile; leaving it down is #1250."""
    compose_dir = tmp_path / "opt-agnes"
    state_dir = tmp_path / "state"
    (compose_dir / "scripts" / "ops").mkdir(parents=True)
    (state_dir / "certs").mkdir(parents=True)
    (compose_dir / "Caddyfile").write_text(":443\n")
    (state_dir / "certs" / "fullchain.pem").write_text("cert\n")
    (state_dir / "certs" / "privkey.pem").write_text("key\n")
    (state_dir / "instance.yaml").write_text(
        "database:\n  backend: side_car\nchat:\n  docker_egress_mode: allowlist\n"
    )
    shutil.copy(RESOLVER, compose_dir / "scripts" / "ops" / RESOLVER.name)
    (compose_dir / ".env").write_text("")

    log = tmp_path / "docker.log"
    bin_dir = tmp_path / "bin"
    _stub_docker(bin_dir, log)
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    helper = _env_get_helper().replace("/opt/agnes", str(compose_dir))
    block = _compose_block().replace("/opt/agnes", str(compose_dir))
    prog = (
        f'set -euo pipefail\n{helper}\nCHANGED=1\nSTATE_DIR="{state_dir}"\n'
        f'COMPOSE_FILE=""\nEXTRACTION_WORKER_REPLICAS=""\n'
        f'COMPOSE_PROFILES="$(_env_get COMPOSE_PROFILES)"\n{block}\n'
    )
    result = subprocess.run([_BASH, "-c", prog], capture_output=True, text=True, env=env, timeout=60)

    assert result.returncode == 0, result.stderr
    argv = log.read_text().splitlines()[1].removeprefix("ARGV=")
    assert "chat-docker-egress" in _profiles(argv)


def _run_without_resolver(tmp_path: Path, running_services: str = "") -> tuple[subprocess.CompletedProcess, list[dict[str, str]]]:
    compose_dir = tmp_path / "opt-agnes"
    state_dir = tmp_path / "state"
    compose_dir.mkdir()
    state_dir.mkdir()

    log = tmp_path / "docker.log"
    bin_dir = tmp_path / "bin"
    _stub_docker(bin_dir, log, running_services)
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"

    (compose_dir / ".env").write_text("")
    helper = _env_get_helper().replace("/opt/agnes", str(compose_dir))
    block = _compose_block().replace("/opt/agnes", str(compose_dir))
    prog = (
        f"set -euo pipefail\n{helper}\nCHANGED=1\n"
        f'STATE_DIR="{state_dir}"\nCOMPOSE_FILE="docker-compose.yml:docker-compose.postgres.yml"\n'
        f'EXTRACTION_WORKER_REPLICAS=""\nCOMPOSE_PROFILES=""\n{block}\n'
    )
    result = subprocess.run([_BASH, "-c", prog], capture_output=True, text=True, env=env, timeout=60)
    calls: list[dict[str, str]] = []
    if log.exists():
        lines = log.read_text().splitlines()
        for i in range(0, len(lines) - 1, 2):
            calls.append({"compose_file": lines[i].removeprefix("COMPOSE_FILE="), "argv": lines[i + 1].removeprefix("ARGV=")})
    return result, calls


# ---------------------------------------------------------------------------
# A project-wide recreate owes the same lifecycle rules as every other one
# ---------------------------------------------------------------------------

_VM_CHAIN = (
    "docker-compose.yml:docker-compose.prod.yml:docker-compose.postgres.yml"
    ":docker-compose.host-mount.yml:docker-compose.postgres-host-mount.yml"
)


def test_the_recreate_preserves_a_multi_replica_extraction_lane(tmp_path):
    """`up -d` with no `--scale` re-asserts a service's DEFAULT replica count,
    so a bare project-wide recreate silently collapses a four-worker
    extraction lane to one container."""
    _result, calls = _run_block(
        tmp_path,
        backend="side_car",
        env_compose_file=f"{_VM_CHAIN}:docker-compose.extraction.yml",
        replicas="4",
    )

    up = [c for c in calls if "up -d" in c["argv"]]
    assert up, f"expected the recreate path; calls={calls}"
    assert "--scale extraction-worker=4" in up[0]["argv"], up[0]["argv"]


def test_no_scale_flag_without_the_extraction_overlay(tmp_path):
    """--scale for a service the resolved config does not define errors
    "no such service", so the flag is gated on the reconciled chain."""
    _result, calls = _run_block(tmp_path, backend="side_car", replicas="4")

    up = [c for c in calls if "up -d" in c["argv"]]
    assert up and "--scale" not in up[0]["argv"], up[0]["argv"]


def test_the_extraction_replica_count_defaults_to_one(tmp_path):
    """An older release's .env carries no AGNES_EXTRACTION_WORKER_REPLICAS;
    the same `:-1` default agnes-auto-upgrade.sh applies."""
    _result, calls = _run_block(
        tmp_path,
        backend="side_car",
        env_compose_file=f"{_VM_CHAIN}:docker-compose.extraction.yml",
        replicas="",
    )

    up = [c for c in calls if "up -d" in c["argv"]]
    assert "--scale extraction-worker=1" in up[0]["argv"], up[0]["argv"]


def test_the_optional_engine_overlay_comes_up_after_the_base_stack(tmp_path):
    """The kai-agent overlay's one-shot migrator fails independently of the
    base stack, so the base chain goes up first WITHOUT it — the split the
    startup script and agnes-auto-upgrade.sh already apply."""
    _result, calls = _run_block(
        tmp_path,
        backend="side_car",
        env_compose_file=f"{_VM_CHAIN}:docker-compose.kai-agent.yml",
    )

    up = [c for c in calls if "up -d" in c["argv"]]
    assert len(up) == 2, f"expected a base pass then a full pass; got {up}"
    assert "docker-compose.kai-agent.yml" not in up[0]["compose_file"]
    assert "docker-compose.kai-agent.yml" in up[1]["compose_file"]
    # The filter must remove only that overlay.
    assert "docker-compose.postgres.yml" in up[0]["compose_file"]
    assert "docker-compose.postgres-host-mount.yml" in up[0]["compose_file"]


def test_a_failing_engine_sidecar_never_keeps_caddy_down(tmp_path):
    """`set -o pipefail` is on, so before the split a failing engine migration
    aborted the run before caddy existed — and with the certificate bytes
    already written the next tick sees CHANGED=0 and never returns here."""
    result, calls = _run_block(
        tmp_path,
        backend="side_car",
        env_compose_file=f"{_VM_CHAIN}:docker-compose.kai-agent.yml",
        fail_up_when_chain_has="docker-compose.kai-agent.yml",
    )

    assert result.returncode == 0, result.stderr
    up = [c for c in calls if "up -d" in c["argv"]]
    assert len(up) == 2 and "docker-compose.kai-agent.yml" not in up[0]["compose_file"]
    assert "kai-agent" in result.stdout


def test_a_failing_base_stack_still_fails_the_run(tmp_path):
    """Only the OPTIONAL overlay is tolerated. A base stack that cannot come
    up is a real failure and must surface on the unit."""
    result, _calls = _run_block(
        tmp_path,
        backend="side_car",
        env_compose_file=f"{_VM_CHAIN}:docker-compose.kai-agent.yml",
        fail_up_when_chain_has="docker-compose.postgres-host-mount.yml",
    )

    assert result.returncode != 0


def test_a_missing_resolver_never_recreates_the_stack(tmp_path):
    """No fallback chain for the MUTATING path: an unresolvable overlay set
    refuses rather than recreating services from a guess."""
    result, calls = _run_without_resolver(tmp_path)

    assert result.returncode != 0
    assert "agnes-compose-file.sh" in result.stderr
    assert not any("up -d" in c["argv"] for c in calls), f"no recreate may run once the chain is unknown: {calls}"


def test_a_missing_resolver_still_reloads_a_running_caddy(tmp_path):
    """The reload only SIGNALS a container that is already running, so it must
    not be gated on the resolver — the alternative is Caddy serving the
    superseded certificate until an operator notices."""
    result, calls = _run_without_resolver(tmp_path, running_services="caddy\n")

    assert result.returncode == 0, result.stderr
    assert any("kill" in c["argv"] for c in calls), f"expected the SIGUSR1 reload, got {calls}"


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
    assert "PROFILE_ARGS" in body


def test_the_header_reads_the_configured_profiles():
    """The harness above replicates this one line; if the script stops reading
    the key, or reads it differently, the profile tests would silently pass
    against a value nothing produces."""
    body = ROTATE.read_text()
    assert 'COMPOSE_PROFILES="$(_env_get COMPOSE_PROFILES)"' in body


def test_the_sandbox_gateway_key_is_never_assigned_or_printed():
    """It is a secret. agnes-auto-upgrade.sh only ever tests it inline, and so
    must this script — no variable, no echo."""
    body = ROTATE.read_text()
    assert "KAI_SANDBOX_GATEWAY_KEY=" not in body
    for line in body.splitlines():
        if "KAI_SANDBOX_GATEWAY_KEY" in line:
            assert line.strip().startswith("[ -n "), line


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


# ---------------------------------------------------------------------------
# The emitted chains are real compose projects
# ---------------------------------------------------------------------------

_DOCKER = shutil.which("docker")


def _compose_config(chain: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["COMPOSE_FILE"] = chain
    env.setdefault("POSTGRES_PASSWORD", "test")
    env.setdefault("JWT_SECRET_KEY", "test")
    env.setdefault("SESSION_SECRET", "test")
    return subprocess.run(
        [_DOCKER, "compose", "--profile", "tls", "config", "--services"],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )


@pytest.mark.skipif(_DOCKER is None, reason="docker CLI not available")
@pytest.mark.parametrize(
    "chain",
    [
        # Postgres side-car, the A1 default.
        "docker-compose.yml:docker-compose.prod.yml:docker-compose.postgres.yml"
        ":docker-compose.host-mount.yml:docker-compose.postgres-host-mount.yml"
        ":docker-compose.tls.yml",
        # Legacy DuckDB app-state.
        "docker-compose.yml:docker-compose.prod.yml:docker-compose.host-mount.yml:docker-compose.tls.yml",
    ],
)
def test_the_emitted_chain_is_a_valid_tls_profile_project(chain):
    """A chain the rotator hands to `up -d` has to load. Resolving the overlays
    correctly is not enough on its own — an overlay can move a service behind a
    profile and leave another service's `depends_on` dangling, which compose
    rejects as an invalid project rather than ignoring."""
    result = _compose_config(chain)
    assert result.returncode == 0, f"{chain}\n{result.stderr}"
    assert "caddy" in result.stdout.split()


@pytest.mark.skipif(_DOCKER is None, reason="docker CLI not available")
def test_a_role_split_chain_is_not_a_valid_tls_profile_project():
    """Why the rotator short-circuits on docker-compose.mtier.yml instead of
    resolving a chain and running `ps` over it: the overlay moves `app` and
    `duckdb-seed` behind profiles the tls profile does not activate, leaving
    several `depends_on` edges dangling, so every compose call over that chain
    — `ps` included — fails. Compose reports only the first such edge and
    which one that is is not stable, so assert the verdict, not the message."""
    result = _compose_config(
        "docker-compose.yml:docker-compose.prod.yml:docker-compose.postgres.yml"
        ":docker-compose.host-mount.yml:docker-compose.postgres-host-mount.yml"
        ":docker-compose.tls.yml:docker-compose.mtier.yml"
    )
    assert result.returncode != 0
    assert "invalid compose project" in result.stderr


# ---------------------------------------------------------------------------
# Delivery: a fix to the rotator has to reach a running VM
# ---------------------------------------------------------------------------

UPGRADE = OPS / "agnes-auto-upgrade.sh"
ROTATE_INSTALL_PATH = "/usr/local/bin/agnes-tls-rotate.sh"


def test_the_image_ships_the_rotator_as_a_host_artifact():
    body = Path("Dockerfile").read_text()
    start = body.index("RUN mkdir -p /opt/agnes-host")
    assert "agnes-tls-rotate.sh" in body[start : body.index("\n\n", start)]


def test_the_upgrade_tick_installs_the_rotator():
    """The systemd timer runs /usr/local/bin/agnes-tls-rotate.sh, which only
    the BOOT script installs. Without this the fixes in this PR would wait for
    a reboot while the compose overlays and the shared resolver land within
    five minutes — and a stale rotator keeps recreating the stack from a stale
    overlay chain, which is the whole defect."""
    body = UPGRADE.read_text()
    assert f'{ROTATE_INSTALL_PATH}.new' in body, (
        "agnes-auto-upgrade.sh must extract the image's agnes-tls-rotate.sh onto the host"
    )
    assert '"$EXTRACT_CID:/opt/agnes-host/agnes-tls-rotate.sh"' in body


def test_the_rotator_install_is_atomic_and_executable():
    """Same contract as the script's own self-update: copy to .new, chmod,
    rename — the running timer keeps reading its old inode."""
    body = UPGRADE.read_text()
    block = body[body.index('"$EXTRACT_CID:/opt/agnes-host/agnes-tls-rotate.sh"') :][:900]
    assert f"chmod +x {ROTATE_INSTALL_PATH}.new" in block
    assert f"mv -f {ROTATE_INSTALL_PATH}.new" in block
    assert f"cmp -s {ROTATE_INSTALL_PATH}.new" in block, "only replace and log on an actual change"


def test_the_rotator_is_not_hashed_as_container_config():
    """CONFIG_FILES feeds hash_config_files, which decides whether containers
    are recreated. A host-script change must not recreate containers."""
    body = UPGRADE.read_text()
    m = re.search(r"agnes_release_config_files\(\) \{\n\s*cat <<'LIST'\n(.*?)\nLIST", Path("scripts/ops/agnes-compose-file.sh").read_text(), re.DOTALL)
    assert m, "agnes-auto-upgrade.sh must declare CONFIG_FILES"
    assert "agnes-tls-rotate.sh" not in m.group(1)
