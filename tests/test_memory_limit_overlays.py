import subprocess
from pathlib import Path

import pytest

RESOLVER = Path("scripts/ops/agnes-compose-file.sh").resolve()
CADDY = "docker-compose.caddy-memory.yml"
POSTGRES = "docker-compose.postgres-memory.yml"


def _run(script: str) -> str:
    result = subprocess.run(["sh", "-c", f'. "{RESOLVER}" && {script}'], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.fixture()
def dirs(tmp_path):
    compose_dir = tmp_path / "opt-agnes"
    compose_dir.mkdir()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    return compose_dir, state_dir


@pytest.mark.parametrize(
    ("files", "backend", "expected"),
    [
        ((), "side_car", []),
        ((CADDY,), "duckdb", [CADDY]),
        ((POSTGRES,), "side_car", [POSTGRES]),
        ((POSTGRES,), "duckdb", []),
        ((CADDY, POSTGRES), "side_car", [CADDY, POSTGRES]),
    ],
)
def test_resolver_engages_memory_overlays_by_file_and_backend(dirs, files, backend, expected):
    compose_dir, state_dir = dirs
    for name in files:
        (compose_dir / name).write_text("services: {}\n")
    resolved = _run(f'agnes_resolve_compose_file "{compose_dir}" "{state_dir}" {backend}').split(":")
    assert [f for f in resolved if f in (CADDY, POSTGRES)] == expected


def test_reconcile_drops_the_postgres_overlay_after_leaving_side_car(dirs):
    compose_dir, state_dir = dirs
    (compose_dir / POSTGRES).write_text("services: {}\n")
    candidate = f"docker-compose.yml:docker-compose.prod.yml:docker-compose.postgres.yml:{POSTGRES}"
    resolved = _run(f'agnes_resolve_compose_file "{compose_dir}" "{state_dir}" duckdb')
    reconciled = _run(f'agnes_compose_file_reconcile "{resolved}" "{candidate}"')
    assert POSTGRES not in reconciled.split(":")
