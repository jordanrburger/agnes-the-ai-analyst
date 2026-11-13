"""Does the Caddyfile the startup script BUILDS actually parse?

A syntax error here does not merely break data apps — Caddy refuses the whole
config, so the PRIMARY site goes down with it. That is the same failure mode an
empty ``DOMAIN_ALIAS`` once caused, and no amount of string-matching in
``test_startup_data_apps_toggle.py`` can catch it: only Caddy's own parser can.

So this test does not re-implement the wiring — it **extracts the real block**
from ``startup-script.sh.tpl`` (between its ``apps-subdomain-caddy`` markers)
and runs it, exactly as ``test_startup_container_metadata_hardening.py`` does
for the metadata rule. A copy would drift; an extract cannot.

Gated behind Docker + an explicit opt-in — never runs in CI or the default
local suite (``pytest.ini``'s default addopts already exclude the ``docker``
marker):

    AGNES_CADDY_VALIDATE=1 .venv/bin/pytest tests/test_caddyfile_apps_subdomain_docker.py -m docker -q

Requires Docker and the ``caddy:2-alpine`` image named in ``docker-compose.yml``
(pulled on first run).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_needs_caddy = pytest.mark.skipif(
    not os.environ.get("AGNES_CADDY_VALIDATE"),
    reason="set AGNES_CADDY_VALIDATE=1 to run (needs Docker + the caddy image)",
)

REPO = Path(__file__).resolve().parents[1]
TPL = REPO / "infra/modules/customer-instance/startup-script.sh.tpl"
CADDY_IMAGE = "caddy:2-alpine"
BASE = "apps.example.com"


def _extract_block() -> str:
    body = TPL.read_text()
    m = re.search(
        r"^# --- apps-subdomain-caddy begin.*?$\n(.*?)^# --- apps-subdomain-caddy end ---$",
        body,
        re.S | re.M,
    )
    assert m, "apps-subdomain-caddy markers missing from the startup script"
    block = m.group(1)
    # The block must be plain shell — a terraform directive would mean the test
    # is executing something the real boot does not.
    assert "${" not in block and "%{" not in block, "block carries template directives"
    return block


OLD_STYLE_GLOBAL = "{\n\ton_demand_tls {\n\t\task http://app:8000/api/data-apps-tls-check\n\t}\n}\n\n"
ASSERTION_HEADER = "Cf-Access-Jwt-Assertion"


def _run_block(tmp_path: Path, base: str) -> Path:
    script = f'set -eu\nAPP_DIR="{tmp_path}"\nAPPS_SUBDOMAIN_BASE="{base}"\n' + _extract_block()
    subprocess.run(["sh", "-c", script], check=True, capture_output=True, text=True)
    return tmp_path / "Caddyfile"


def _build_caddyfile(tmp_path: Path, base: str = BASE, prefix: str = "") -> Path:
    (tmp_path / "Caddyfile").write_text(prefix + (REPO / "Caddyfile").read_text())
    shutil.copy(REPO / "deploy/caddy/Caddyfile.apps-subdomain", tmp_path / "Caddyfile.apps-subdomain")
    return _run_block(tmp_path, base)


def _validate(path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "docker", "run", "--rm",
            "-v", f"{path}:/etc/caddy/Caddyfile:ro",
            "-e", f"APPS_SUBDOMAIN_BASE={BASE}",
            "-e", "DOMAIN=example.com",
            "-e", "CADDY_TLS=tls ops@example.com",
            "-e", "DOMAIN_ALIAS=127.0.0.1:8081",
            CADDY_IMAGE,
            "caddy", "validate", "--config", "/etc/caddy/Caddyfile",
        ],
        capture_output=True,
        text=True,
    )


def _global_blocks(text: str) -> int:
    return len(re.findall(r"^\{$", text, re.M))


@pytest.mark.docker
@_needs_caddy
def test_generated_caddyfile_parses(tmp_path):
    merged = _build_caddyfile(tmp_path)
    text = merged.read_text()
    assert text.startswith("{\n"), text[:120]
    assert _global_blocks(text) == 1
    assert "log default" in text and ASSERTION_HEADER in text.split("\n\n", 1)[0]
    assert "on_demand_tls" in text and "*.{$APPS_SUBDOMAIN_BASE}" in text

    r = _validate(merged)
    assert r.returncode == 0, f"caddy validate failed:\n{r.stdout}\n{r.stderr}"


@pytest.mark.docker
@_needs_caddy
def test_no_base_still_gets_the_default_logger_filter(tmp_path):
    original = (REPO / "Caddyfile").read_text()
    merged = _build_caddyfile(tmp_path, base="")
    text = merged.read_text()
    assert text.startswith("{\n") and _global_blocks(text) == 1
    assert "log default" in text and ASSERTION_HEADER in text.split("\n\n", 1)[0]
    assert "on_demand_tls" not in text and "*.{$APPS_SUBDOMAIN_BASE}" not in text
    assert text.endswith(original)

    r = _validate(merged)
    assert r.returncode == 0, f"caddy validate failed:\n{r.stdout}\n{r.stderr}"


@pytest.mark.docker
@_needs_caddy
@pytest.mark.parametrize("base", [BASE, ""])
def test_running_the_block_twice_is_idempotent(tmp_path, base):
    merged = _build_caddyfile(tmp_path, base=base)
    first = merged.read_text()

    _run_block(tmp_path, base)

    assert merged.read_text() == first, "second run mutated the Caddyfile"
    assert _global_blocks(first) == 1
    r = _validate(merged)
    assert r.returncode == 0, f"caddy validate failed after a second boot:\n{r.stdout}\n{r.stderr}"


@pytest.mark.docker
@_needs_caddy
def test_a_caddyfile_wired_by_an_older_script_is_left_untouched(tmp_path):
    merged = _build_caddyfile(tmp_path, base="", prefix=OLD_STYLE_GLOBAL)
    assert merged.read_text().startswith(OLD_STYLE_GLOBAL)
    before = merged.read_text()

    _run_block(tmp_path, BASE)

    assert merged.read_text() == before
    assert _global_blocks(before) == 1 and "log default" not in before


def test_missing_fragment_warns_and_keeps_the_logger_block(tmp_path):
    (tmp_path / "Caddyfile").write_text((REPO / "Caddyfile").read_text())
    script = f'set -eu\nAPP_DIR="{tmp_path}"\nAPPS_SUBDOMAIN_BASE="{BASE}"\n' + _extract_block()
    r = subprocess.run(["sh", "-c", script], check=True, capture_output=True, text=True)
    text = (tmp_path / "Caddyfile").read_text()
    assert "WARN" in r.stderr
    assert "log default" in text and "on_demand_tls" not in text and "*.{$APPS_SUBDOMAIN_BASE}" not in text


def test_no_base_configured_adds_only_the_logger_block(tmp_path):
    """An empty base would produce the site address `*.` and take the primary
    site down at config parse, so no-base must never wire the fragment."""
    shutil.copy(REPO / "deploy/caddy/Caddyfile.apps-subdomain", tmp_path / "Caddyfile.apps-subdomain")
    original = (REPO / "Caddyfile").read_text()
    (tmp_path / "Caddyfile").write_text(original)

    text = _run_block(tmp_path, "").read_text()

    assert text.endswith(original)
    assert "on_demand_tls" not in text and "*." not in text.replace(original, "")
