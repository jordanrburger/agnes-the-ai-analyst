"""Contract: the optional Artifacts reader-host site block in the main Caddyfile.

The reader host (`artifacts.host`, docs/artifacts.md) is a SEPARATE hostname
served by the same app container. Without a site block for it the shipped
proxy answers the name with nothing at all — the feature is unreachable on
every `tls_mode = "caddy"` deployment, and a hand edit on the VM does not
survive the next auto-upgrade (the Caddyfile is restored from the image).

The block is made optional the same way the DOMAIN_ALIAS block is: an env
placeholder with an inert, non-public default, defaulted again by Compose's
`:-` so an empty-but-set value is just as inert. Properties pinned here:

1. The default address is non-public and distinct from every other block's —
   a resolvable default would drive an ACME issuance on every deployment.
2. No explicit `tls` directive — automatic HTTPS picks the issuer per name
   (public ACME for a real host, internal for the inert default). In PKI mode
   the primary block's loaded certificate covers the reader host when the
   rotator's CSR carries it as a SAN (docs/adr/0009).
3. No framing / CSP / sniffing headers set by the proxy. The app sets the
   reader host's whole header posture itself (`app/artifacts/headers.py`), and
   Caddy's `header` SETS values — a copied `X-Frame-Options "DENY"` would break
   the review page's own frame and the main origin's compare-modal embed.
4. The same app proxy as the primary block (SSE flush, real-peer XFF), and
   `/metrics` stays unreachable through it.

Text assertions, no Caddy binary; the parse itself is covered by the
opt-in Docker test at the bottom (`AGNES_CADDY_VALIDATE=1`).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_CADDYFILE = _ROOT / "Caddyfile"
_TPL = _ROOT / "infra" / "modules" / "customer-instance" / "startup-script.sh.tpl"


def _artifacts_block(text: str) -> str:
    m = re.search(r"^\{\$AGNES_ARTIFACTS_HOST:[^}]*\}\s*\{", text, re.MULTILINE)
    assert m, "expected a `{$AGNES_ARTIFACTS_HOST:<default>} {` site block in the Caddyfile"
    depth = 1
    i = m.end()
    while i < len(text) and depth:
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
        i += 1
    return text[m.start() : i]


def _directives(block: str) -> str:
    return "\n".join(ln for ln in block.splitlines() if not ln.strip().startswith("#"))


def test_default_address_is_non_public_and_unique():
    text = _CADDYFILE.read_text()
    m = re.search(r"^\{\$AGNES_ARTIFACTS_HOST:([^}]*)\}", text, re.MULTILINE)
    assert m, "expected `{$AGNES_ARTIFACTS_HOST:<default>}` as the site address"
    default = m.group(1)
    host = default.rsplit(":", 1)[0] if ":" in default else default
    assert host in ("localhost", "127.0.0.1", "[::1]"), (
        f"reader-host default {default!r} must be non-public — a resolvable default "
        "makes every deployment attempt an ACME issuance for it"
    )
    alias = re.search(r"^\{\$DOMAIN_ALIAS:([^}]*)\}", text, re.MULTILINE)
    assert alias and alias.group(1) != default, (
        "the reader-host default must differ from the DOMAIN_ALIAS default — two "
        "site blocks with one address stop Caddy from starting"
    )


def test_no_explicit_tls_directive():
    directives = _directives(_artifacts_block(_CADDYFILE.read_text()))
    assert "CADDY_TLS" not in directives
    assert not re.search(r"^\s*tls\b", directives, re.MULTILINE), (
        "no `tls` directive — a pinned issuer loops on the inert default, and in PKI "
        "mode Caddy serves the reader host from the primary block's loaded certificate "
        "once its SANs cover it"
    )
    assert "on_demand" not in directives


def test_rotator_adds_the_reader_host_to_the_csr_subject_alt_names():
    script = (_ROOT / "scripts" / "ops" / "agnes-tls-rotate.sh").read_text()
    assert "AGNES_ARTIFACTS_HOST" in script
    assert "DOMAIN_ALIAS" in script
    assert "desired_sans" in script


def test_proxy_does_not_set_the_apps_security_headers():
    directives = _directives(_artifacts_block(_CADDYFILE.read_text()))
    for header in (
        "X-Frame-Options",
        "Content-Security-Policy",
        "X-Content-Type-Options",
        "Referrer-Policy",
        "Permissions-Policy",
        "Cache-Control",
        "X-Robots-Tag",
    ):
        assert header not in directives, (
            f"{header} is owned by the app on the reader host (app/artifacts/headers.py); "
            "Caddy's `header` would overwrite it"
        )


def test_hsts_is_only_a_default_the_app_can_override():
    directives = _directives(_artifacts_block(_CADDYFILE.read_text()))
    assert re.search(r'^\s*\?Strict-Transport-Security\s+"max-age=31536000"', directives, re.MULTILINE), (
        "HSTS on the reader host must be set only when the app did not set it (`?` prefix)"
    )
    assert "-Server" in directives


def test_proxies_to_the_app_like_the_primary_block():
    block = _artifacts_block(_CADDYFILE.read_text())
    assert "reverse_proxy app:8000" in block
    assert "header_up X-Forwarded-Proto https" in block
    assert "header_up X-Forwarded-For {remote_host}" in block
    assert "flush_interval -1" in block, "live-data SSE on the reader host must not be buffered"


def test_metrics_is_denied_on_the_reader_host():
    block = _artifacts_block(_CADDYFILE.read_text())
    assert "@metrics path /metrics" in block
    assert "respond @metrics 404" in block


def test_compose_defaults_the_host_so_an_empty_value_is_inert():
    text = (_ROOT / "docker-compose.yml").read_text()
    assert re.search(r"^\s*- AGNES_ARTIFACTS_HOST=\$\{AGNES_ARTIFACTS_HOST:-127\.0\.0\.1:\d+\}$", text, re.MULTILINE), (
        "the caddy service must default AGNES_ARTIFACTS_HOST with Compose's `:-` form"
    )


def test_compose_does_not_force_the_host_onto_the_app_service():
    """The app reads `.env` through `env_file`. An interpolated
    `AGNES_ARTIFACTS_HOST=${AGNES_ARTIFACTS_HOST:-}` on the app service would
    hand it an EMPTY value whenever `.env` omits the line — and an empty env
    value overrides `artifacts.host` from instance.yaml."""
    import yaml

    compose = yaml.safe_load((_ROOT / "docker-compose.yml").read_text())
    app_env = compose["services"]["app"].get("environment") or []
    assert not any(isinstance(e, str) and e.startswith("AGNES_ARTIFACTS_HOST") for e in app_env)


# --------------------------------------------------------------------------
# Opt-in: Caddy's own parser over the shipped file, host unset and set.
# --------------------------------------------------------------------------


def _validate(env: dict[str, str]) -> subprocess.CompletedProcess:
    args = ["docker", "run", "--rm", "-v", f"{_CADDYFILE}:/etc/caddy/Caddyfile:ro"]
    for k, v in env.items():
        args += ["-e", f"{k}={v}"]
    args += ["caddy:2-alpine", "caddy", "validate", "--config", "/etc/caddy/Caddyfile"]
    return subprocess.run(args, capture_output=True, text=True, check=False)


_BASE_ENV = {
    "DOMAIN": "agnes.example.com",
    "CADDY_TLS": "tls ops@example.com",
    "DOMAIN_ALIAS": "127.0.0.1:8081",
}


@pytest.mark.docker
@pytest.mark.skipif(
    not os.environ.get("AGNES_CADDY_VALIDATE") or not shutil.which("docker"),
    reason="set AGNES_CADDY_VALIDATE=1 to run (needs Docker + the caddy image)",
)
@pytest.mark.parametrize("host", ["127.0.0.1:8082", "hub.agnes.example.com"])
def test_caddyfile_parses_with_and_without_a_reader_host(host):
    r = _validate({**_BASE_ENV, "AGNES_ARTIFACTS_HOST": host})
    assert r.returncode == 0, f"caddy validate failed:\n{r.stdout}\n{r.stderr}"


# --------------------------------------------------------------------------
# Startup script: the .env lines the block (and the app) read.
# --------------------------------------------------------------------------


def _render(**overrides) -> str:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _startup_template_vars import BASE_VARS
    from _tf_template import render_template

    # Datadog args are not in BASE_VARS (same as
    # tests/test_startup_chat_provider_toggle.py::_render).
    variables = {
        **BASE_VARS,
        "enable_datadog": False,
        "datadog_api_key_secret": "",
        "datadog_agent_version": "",
        "datadog_files_b64": {},
        **overrides,
    }
    return render_template(_TPL.read_text(), variables)


def test_startup_writes_no_artifacts_lines_when_unset():
    rendered = _render()
    assert "AGNES_ARTIFACTS_HOST=" not in rendered
    assert "AGNES_ARTIFACTS_ENABLED=" not in rendered
    assert "AGNES_ARTIFACTS_OBJECT_STORE_BUCKET=" not in rendered


def test_startup_writes_the_full_artifacts_env_when_set():
    rendered = _render(
        artifacts_host="hub.agnes.example.com",
        artifacts_bucket="agnes-acme-artifacts",
        artifacts_prefix="agnes/artifacts/agnes-prod",
    )
    for line in (
        "AGNES_ARTIFACTS_ENABLED=true",
        "AGNES_ARTIFACTS_HOST=hub.agnes.example.com",
        "AGNES_ARTIFACTS_OBJECT_STORE_BUCKET=agnes-acme-artifacts",
        "AGNES_ARTIFACTS_OBJECT_STORE_PREFIX=agnes/artifacts/agnes-prod",
        "AGNES_ARTIFACTS_OBJECT_STORE_ENDPOINT_URL=https://storage.googleapis.com",
        "AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY_ENV=AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY",
        "AGNES_ARTIFACTS_OBJECT_STORE_SECRET_KEY_ENV=AGNES_ARTIFACTS_OBJECT_STORE_SECRET_KEY",
    ):
        assert re.search(rf"^{re.escape(line)}$", rendered, re.MULTILINE), line
    assert rendered.count("AGNES_ARTIFACTS_HOST=") == 1
    # The block sits inside the unquoted .env heredoc: it must not break the
    # script (a stray backtick or `$` in its comments would).
    r = subprocess.run(["bash", "-n"], input=rendered, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr


def _gcs_rendered() -> str:
    return _render(
        artifacts_host="hub.agnes.example.com",
        artifacts_bucket="agnes-acme-artifacts",
        artifacts_prefix="agnes/artifacts/agnes-prod",
        artifacts_store_backend="gcs",
    )


def test_startup_writes_no_s3_key_lines_for_the_gcs_backend():
    rendered = _gcs_rendered()
    assert "AGNES_ARTIFACTS_OBJECT_STORE_BUCKET=agnes-acme-artifacts" in rendered
    assert "AGNES_ARTIFACTS_OBJECT_STORE_PREFIX=agnes/artifacts/agnes-prod" in rendered
    for absent in ("_ENDPOINT_URL=", "_REGION=", "_ACCESS_KEY_ENV=", "_SECRET_KEY_ENV="):
        assert f"AGNES_ARTIFACTS_OBJECT_STORE{absent}" not in rendered
    r = subprocess.run(["bash", "-n"], input=rendered, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr


def test_startup_leaves_the_backend_alone_on_a_vm_without_artifacts():
    assert "artifacts.object_store.backend" not in _render()


def _backend_writer(rendered: str, backend: str) -> str:
    marker = f'"$INSTANCE_YAML" "{backend}" <<\'PY\'\n'
    start = rendered.index(marker) + len(marker)
    return rendered[start : rendered.index("\nPY\n", start)]


@pytest.mark.parametrize("backend", ["gcs", "s3"])
def test_the_backend_writer_sets_only_the_backend_key(tmp_path, backend):
    yaml = pytest.importorskip("yaml")
    rendered = _render(
        artifacts_host="hub.agnes.example.com",
        artifacts_bucket="agnes-acme-artifacts",
        artifacts_prefix="agnes/artifacts/agnes-prod",
        artifacts_store_backend=backend,
    )
    instance_yaml = tmp_path / "instance.yaml"
    instance_yaml.write_text(
        "database:\n  backend: side_car\n"
        "artifacts:\n  download_mode: stream\n  object_store:\n    backend: local\n    region: eu\n"
    )
    script = tmp_path / "writer.py"
    script.write_text(_backend_writer(rendered, backend))

    subprocess.run([sys.executable, str(script), str(instance_yaml), backend], check=True)

    assert yaml.safe_load(instance_yaml.read_text()) == {
        "database": {"backend": "side_car"},
        "artifacts": {"download_mode": "stream", "object_store": {"backend": backend, "region": "eu"}},
    }
