"""Functional merge test: Caddy's storage is bound onto the data disk.

Caddy keeps issued certificates AND the ACME account key under
``$XDG_DATA_HOME/caddy``, which the official image sets to ``/data``. While
that path was the ``caddy_data`` named volume it lived on the VM's boot disk,
so every VM replacement destroyed it and Caddy ordered a fresh certificate.
Let's Encrypt allows five per identifier set per seven days, refilling one
every 34 hours, and past the limit the order falls through to whatever issuer
Caddy's chain reaches next — an outcome nobody chose.
``docker-compose.host-mount.yml`` binds the host ``/data/caddy`` there instead.

What decides this is the MERGED model, not one file's YAML: the entry sits in a
``volumes: !override`` block, which replaces the base service's entire list
rather than adding to it, and a block in this repo has already silently dropped
mounts that way. So this runs a real ``docker compose config`` over the chain a
Terraform-deployed VM assembles and reads the result — including the five
mounts that must survive the override untouched.

``caddy`` is gated behind the ``tls`` compose profile, hence ``--profile tls``.

Skips when docker compose is unavailable. No daemon is required — ``config``
only parses and merges. Any other failure is a real regression and fails
loudly.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent

# The chain a Terraform-deployed VM assembles (scripts/ops/agnes-compose-file.sh
# builds this COMPOSE_FILE for the default side-car Postgres backend).
DEPLOYED_CHAIN = [
    "docker-compose.yml",
    "docker-compose.prod.yml",
    "docker-compose.postgres.yml",
    "docker-compose.host-mount.yml",
    "docker-compose.postgres-host-mount.yml",
]

VM_ENV = """\
AGNES_TAG=stable
AGNES_IMAGE_REPO=ghcr.io/keboola/agnes-the-ai-analyst
DOMAIN=agnes.example.com
CADDY_TLS=tls ops@example.com
JWT_SECRET_KEY=test-jwt
SESSION_SECRET=test-session
POSTGRES_PASSWORD=test-pg
"""

# The caddy service's `volumes: !override` list, as the merged model reports it.
# A mount that survives the override with the wrong source, the wrong type or
# the wrong mode is as broken as one the override dropped, so these are whole
# records rather than a set of targets. `caddy_config` is one of the entries
# such a block has already dropped once; it stays a named volume on purpose —
# autosaved adapter config, no certificate material, nothing to carry across a
# replacement.
EXPECTED_MOUNT_COUNT = 6


def _expected_mounts(project: Path) -> dict[str, dict]:
    """Target -> the full mount record `docker compose config` must produce."""
    return {
        "/etc/caddy/Caddyfile": {
            "type": "bind",
            "source": str(project / "Caddyfile"),
            "target": "/etc/caddy/Caddyfile",
            "read_only": True,
        },
        "/caddy-static": {
            "type": "bind",
            "source": str(project / "static"),
            "target": "/caddy-static",
            "read_only": True,
        },
        "/certs": {"type": "bind", "source": "/data/state/certs", "target": "/certs", "read_only": True},
        "/data": {"type": "bind", "source": "/data/caddy", "target": "/data", "read_only": False},
        "/config": {"type": "volume", "source": "caddy_config", "target": "/config", "read_only": False},
        "/srv": {"type": "bind", "source": "/data", "target": "/srv", "read_only": True},
    }


@pytest.fixture(scope="module")
def compose_available():
    if shutil.which("docker") is None:
        pytest.skip("docker not on PATH")
    probe = subprocess.run(["docker", "compose", "version"], capture_output=True, text=True, timeout=60, check=False)
    if probe.returncode != 0:
        pytest.skip("docker compose plugin unavailable")


@pytest.fixture()
def project(tmp_path: Path, compose_available) -> Path:
    """A VM-like compose project dir: the repo's real deployed chain + a
    VM-like .env."""
    for name in DEPLOYED_CHAIN:
        shutil.copy(REPO / name, tmp_path / name)
    (tmp_path / ".env").write_text(VM_ENV)
    return tmp_path


def _caddy_mounts(project: Path) -> list[dict]:
    cmd = ["docker", "compose", "--profile", "tls"]
    for f in DEPLOYED_CHAIN:
        cmd += ["-f", f]
    cmd += ["config", "--format", "json"]
    proc = subprocess.run(cmd, cwd=project, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"docker compose config failed:\n{proc.stderr}")
    services = json.loads(proc.stdout)["services"]
    assert "caddy" in services, "the tls profile must put the caddy service in the merged model"
    return services["caddy"]["volumes"]


def _record(mount: dict) -> dict:
    """The four fields that decide what a mount does. The merged model omits
    ``read_only`` entirely when the mount is writable."""
    return {
        "type": mount["type"],
        "source": mount["source"],
        "target": mount["target"],
        "read_only": mount.get("read_only", False),
    }


def test_caddy_data_is_a_writable_host_bind_on_the_data_disk(project: Path):
    """One mount at /data, a writable bind of the host /data/caddy — never a
    volume, never read-only.

    A named volume here is the bug itself: it resolves under
    /var/lib/docker/volumes on the boot disk, which a VM replacement discards.
    A read-only bind is the opposite failure and just as quiet: the path and
    the disk are right, and Caddy can serve what is already there but can
    neither complete an ACME order nor renew.
    """
    mounts = _caddy_mounts(project)

    at_data = [m for m in mounts if m["target"] == "/data"]
    assert len(at_data) == 1, f"caddy must have exactly one mount at /data, got {at_data}"

    mount = _record(at_data[0])
    assert mount["type"] == "bind", (
        f"caddy's /data must be a host bind, not {mount['type']} — a named volume lives on the boot disk "
        "and takes the certificate with it on every VM replacement"
    )
    assert mount["source"] == "/data/caddy", (
        f"caddy's /data must be bound to the host /data/caddy (the data disk), got {mount['source']!r}"
    )
    assert mount["source"] != "caddy_data"
    assert mount["read_only"] is False, (
        "caddy's /data must be writable — Caddy writes the ACME account key and every issued certificate "
        "under it, so a read-only bind leaves the instance unable to issue or renew"
    )
    assert mount == _expected_mounts(project)["/data"]


def test_the_override_keeps_every_other_caddy_mount(project: Path):
    """`volumes: !override` replaces the base list wholesale — the five mounts
    the change does not touch must come through with their source, type and
    mode unchanged, and nothing may join them."""
    mounts = [_record(m) for m in _caddy_mounts(project)]
    expected = _expected_mounts(project)
    assert len(expected) == EXPECTED_MOUNT_COUNT

    assert len(mounts) == EXPECTED_MOUNT_COUNT, (
        f"caddy must have exactly {EXPECTED_MOUNT_COUNT} mounts, got {len(mounts)}: {mounts}"
    )
    by_target = {m["target"]: m for m in mounts}
    assert by_target.keys() == expected.keys(), (
        f"unexpected caddy mount targets: {sorted(by_target.keys() ^ expected.keys())}"
    )

    for target, want in expected.items():
        if target == "/data":
            continue  # asserted above, with the reasoning that belongs to it
        assert by_target[target] == want, f"the override changed the mount at {target}"
