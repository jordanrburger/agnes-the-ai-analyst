"""Contract for pinning the third-party images the stack runs.

A deployment can pin the reverse proxy and the Postgres side-cars by digest
(typically to images in a registry it controls) through the
customer-instance module's ``caddy_image`` / ``postgres_image`` variables. The
seam is two ``.env`` keys, ``AGNES_CADDY_IMAGE`` / ``AGNES_POSTGRES_IMAGE``:

* every compose file and module-written overlay that runs one of those images
  interpolates its key with today's literal as the default, so a deployment
  that sets nothing resolves exactly the image it always did;
* ``startup-script.sh.tpl`` writes a key into ``/opt/agnes/.env`` only when
  the variable is set, and authenticates a ``*-docker.pkg.dev`` host before
  the first ``docker compose pull``;
* ``agnes-auto-upgrade.sh`` and ``agnes-state-applier.sh`` need nothing new:
  both run ``docker compose`` from ``/opt/agnes``, whose ``.env`` compose
  reads for interpolation.

The variables' plan-time validation is exercised by
``infra/modules/customer-instance/tests/third_party_image_pins.tftest.hcl``
(``terraform test``, run by the infra-validate workflow).
"""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _startup_template_vars import BASE_VARS
from _tf_template import render_template

REPO = Path(__file__).resolve().parent.parent
MODULE = REPO / "infra/modules/customer-instance"
TPL = MODULE / "startup-script.sh.tpl"
PG_ROLE_SCRIPT = MODULE / "files/datadog/agnes-datadog-pg-role.sh"

CADDY_DEFAULT = "caddy:2-alpine"
POSTGRES_DEFAULT = "postgres:16-alpine"
CADDY_INTERPOLATED = "${AGNES_CADDY_IMAGE:-" + CADDY_DEFAULT + "}"
POSTGRES_INTERPOLATED = "${AGNES_POSTGRES_IMAGE:-" + POSTGRES_DEFAULT + "}"

DIGEST = "sha256:" + "0123456789abcdef" * 4
CADDY_PIN = f"europe-west1-docker.pkg.dev/example-project/mirror/caddy@{DIGEST}"
POSTGRES_PIN = f"registry.example:5000/mirror/postgres:16-alpine@{DIGEST}"

REGISTRY_AUTH_BEGIN = "# --- third-party-image-registry-auth begin"
REGISTRY_AUTH_END = "# --- third-party-image-registry-auth end ---"


def _image_refs(text: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"^\s*image:\s*(\S+)\s*$", text, re.MULTILINE)]


def _render(**overrides) -> str:
    variables = dict(BASE_VARS)
    variables.update(
        enable_datadog=False,
        datadog_api_key_secret="",
        datadog_agent_version="",
        datadog_files_b64={},
    )
    variables.update(overrides)
    return render_template(TPL.read_text(), variables)


def _render_with_side_cars(**overrides) -> str:
    """Kai-agent engine and dispatcher both on: every module-written overlay
    that runs a Postgres side-car is rendered."""
    return _render(
        kai_agent_enabled=True,
        kai_agent_image="example.registry/kai-agent:1",
        kai_agent_jwt_secret="kai-host-jwt-secret",
        kai_agent_e2b_key_secret="e2b-api-key",
        dispatcher_enabled=True,
        dispatcher_image="example.registry/dispatcher:1",
        dispatcher_key_secret="dispatcher-key",
        dispatcher_vertex_sa_secret="dispatcher-vertex-sa",
        dispatcher_policies_b64="ZGVmYXVsdDoge30K",
        **overrides,
    )


def _heredoc(rendered: str, delimiter: str) -> str:
    m = re.search(rf"<<'?{delimiter}'?\n(.*?)\n{delimiter}\n", rendered, re.DOTALL)
    assert m, f"the rendered startup script must write a {delimiter} heredoc"
    return m.group(1)


def _env_lines(rendered: str) -> list[str]:
    return _heredoc(rendered, "ENVEOF").splitlines()


# --- compose files ----------------------------------------------------------


def test_every_compose_file_interpolates_the_pins_with_the_literal_defaults():
    """A single literal ``caddy:``/``postgres:`` reference would keep that
    service on the public image whatever the deployment pinned."""
    seen = {"caddy": 0, "postgres": 0}
    for path in sorted(REPO.glob("docker-compose*.yml")):
        for ref in _image_refs(path.read_text()):
            if "caddy" in ref:
                assert ref == CADDY_INTERPOLATED, f"{path.name}: {ref}"
                seen["caddy"] += 1
            elif "postgres" in ref:
                assert ref == POSTGRES_INTERPOLATED, f"{path.name}: {ref}"
                seen["postgres"] += 1
    # docker-compose.yml's caddy + docker-compose.mtier.yml's caddy-mtier, and
    # docker-compose.postgres.yml's side-car.
    assert seen == {"caddy": 2, "postgres": 1}, f"did the image lines move? {seen}"


def test_module_written_overlays_interpolate_the_postgres_pin():
    rendered = _render_with_side_cars()
    for delimiter, service in (("KAIYAML", "kai-agent-pg"), ("DISPYAML", "dispatcher-pg")):
        services = yaml.safe_load(_heredoc(rendered, delimiter))["services"]
        assert services[service]["image"] == POSTGRES_INTERPOLATED, service
    template_refs = _image_refs(TPL.read_text().replace("$${", "${"))
    bare = [ref for ref in template_refs if ref.startswith(("caddy", "postgres"))]
    assert not bare, f"startup-script.sh.tpl still hardcodes {bare}"


@pytest.fixture(scope="module")
def compose_available():
    if shutil.which("docker") is None:
        pytest.skip("docker not on PATH")
    probe = subprocess.run(["docker", "compose", "version"], capture_output=True, text=True, timeout=60, check=False)
    if probe.returncode != 0:
        pytest.skip("docker compose plugin unavailable")


VM_ENV = "AGNES_TAG=stable\nJWT_SECRET_KEY=test-jwt\nSESSION_SECRET=test-session\nPOSTGRES_PASSWORD=test-pg\n"
VM_CHAIN = [
    "docker-compose.yml",
    "docker-compose.prod.yml",
    "docker-compose.postgres.yml",
    "docker-compose.host-mount.yml",
    "docker-compose.postgres-host-mount.yml",
]


def _compose_images(project: Path, files: list[str], env: str, profiles: tuple[str, ...] = ()) -> dict:
    (project / ".env").write_text(env)
    cmd = ["docker", "compose"]
    for f in files:
        cmd += ["-f", f]
    for p in profiles:
        cmd += ["--profile", p]
    cmd += ["config", "--format", "json"]
    # A pin exported in the caller's shell would outrank .env.
    env_vars = {k: v for k, v in os.environ.items() if k not in ("AGNES_CADDY_IMAGE", "AGNES_POSTGRES_IMAGE")}
    proc = subprocess.run(cmd, cwd=project, env=env_vars, capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode == 0, f"docker compose config failed:\n{proc.stderr}"
    return {name: svc.get("image") for name, svc in json.loads(proc.stdout)["services"].items()}


@pytest.mark.parametrize(
    ("env_extra", "caddy", "postgres"),
    [
        ("", CADDY_DEFAULT, POSTGRES_DEFAULT),
        (f"AGNES_CADDY_IMAGE={CADDY_PIN}\nAGNES_POSTGRES_IMAGE={POSTGRES_PIN}\n", CADDY_PIN, POSTGRES_PIN),
    ],
    ids=["unset", "pinned"],
)
def test_vm_compose_chain_resolves_the_pins_from_dot_env(tmp_path, compose_available, env_extra, caddy, postgres):
    """The recurring host scripts run a bare ``docker compose`` in the project
    directory, so ``.env`` is the only place the pins can come from."""
    for name in VM_CHAIN:
        shutil.copy(REPO / name, tmp_path / name)
    images = _compose_images(tmp_path, VM_CHAIN, VM_ENV + env_extra, profiles=("tls",))
    assert images["caddy"] == caddy
    assert images["postgres"] == postgres


@pytest.mark.parametrize(
    ("env_extra", "postgres"),
    [("", POSTGRES_DEFAULT), (f"AGNES_POSTGRES_IMAGE={POSTGRES_PIN}\n", POSTGRES_PIN)],
    ids=["unset", "pinned"],
)
def test_kai_agent_overlay_resolves_the_postgres_pin_from_dot_env(tmp_path, compose_available, env_extra, postgres):
    # The overlay exactly as the VM writes it, with its engine env_file pointed
    # at an empty stand-in (compose refuses a missing env_file).
    (tmp_path / "kai-agent.env").write_text("")
    overlay = _heredoc(_render_with_side_cars(), "KAIYAML") + "\n"
    (tmp_path / "docker-compose.kai-agent.yml").write_text(
        overlay.replace("/opt/agnes/kai-agent/.env", str(tmp_path / "kai-agent.env"))
    )
    env = VM_ENV + "KAI_AGENT_IMAGE=example.registry/kai-agent:1\nKAI_AGENT_PG_PASSWORD=test\n" + env_extra
    images = _compose_images(tmp_path, ["docker-compose.kai-agent.yml"], env)
    assert images["kai-agent-pg"] == postgres


# --- module variables -------------------------------------------------------


def _variable_block(body: str, name: str) -> str:
    m = re.search(rf'^variable "{name}" \{{\n(.*?)^\}}\n', body, re.MULTILINE | re.DOTALL)
    assert m, f'variables.tf must declare variable "{name}"'
    return m.group(1)


def _validation_patterns(name: str) -> list[str]:
    """Every `var.<name> == "" || can(regex("...", var.<name>))` pattern, with
    HCL's string escaping undone so Python can evaluate it."""
    block = _variable_block((MODULE / "variables.tf").read_text(), name)
    patterns = re.findall(rf'condition\s*=\s*var\.{name} == "" \|\| can\(regex\("([^"]+)", var\.{name}\)\)', block)
    return [p.replace("\\\\", "\\") for p in patterns]


def _accepted(name: str, ref: str) -> bool:
    return all(re.search(p, ref) for p in _validation_patterns(name))


def test_module_declares_both_variables_optional_and_validated_alike():
    body = (MODULE / "variables.tf").read_text()
    for name in ("caddy_image", "postgres_image"):
        block = _variable_block(body, name)
        assert re.search(r"^\s*type\s*=\s*string$", block, re.MULTILINE), name
        assert re.search(r'^\s*default\s*=\s*""$', block, re.MULTILINE), (
            f"{name} must default to the inert empty string"
        )
    caddy = _validation_patterns("caddy_image")
    postgres = _validation_patterns("postgres_image")
    assert len(caddy) == 2, "caddy_image must validate the reference grammar and require a digest"
    # Terraform 1.7 validations cannot share a local, so the grammar and the
    # digest rule are written twice; the two copies must not drift apart.
    # postgres_image carries one more rule: the repository name.
    assert len(postgres) == 3 and postgres[:2] == caddy


@pytest.mark.parametrize(
    ("name", "repository"),
    [("caddy_image", "registry.example/caddy"), ("postgres_image", "localhost:5000/team_a/db.mirror/postgres")],
)
def test_a_pin_must_carry_a_digest(name, repository):
    """A tag-only reference is no pin: the auto-upgrade tick pulls a moved tag
    but recreates only on app-image or host-file drift, so it never deploys."""
    assert not _accepted(name, f"{repository}:2-alpine")
    assert _accepted(name, f"{repository}:2-alpine@{DIGEST}")
    assert _accepted(name, f"{repository}@{DIGEST}")


@pytest.mark.parametrize(
    ("ref", "accepted"),
    [
        (f"{POSTGRES_DEFAULT}@{DIGEST}", True),
        (f"registry.example/mirror/postgres@{DIGEST}", True),
        (POSTGRES_PIN, True),
        (f"localhost:5000/team_a/db.mirror/postgres:16-alpine@{DIGEST}", True),
        (POSTGRES_DEFAULT, False),
        (f"registry.example/hardened-postgres:16@{DIGEST}", False),
        (f"registry.example/postgres/extra:16@{DIGEST}", False),
        (f"postgres:5000/mirror/db:16@{DIGEST}", False),
        (f"registry.example/mirror/postgres-16:16@{DIGEST}", False),
    ],
)
def test_every_accepted_postgres_pin_is_one_the_datadog_bootstrap_selects(ref, accepted):
    """A pin the module accepts but the monitoring-role bootstrap skips would
    silently drop Datadog database monitoring for that side-car."""
    assert _accepted("postgres_image", ref) is accepted
    m = re.search(r'case "\$image" in\n\s*(.+?)\) ;;\n', PG_ROLE_SCRIPT.read_text())
    assert m, "agnes-datadog-pg-role.sh must select side-cars with a case on $image"
    snippet = f'case "$1" in\n    {m.group(1)}) echo match ;;\n    *) echo skip ;;\nesac\n'
    proc = subprocess.run(["bash", "-c", snippet, "_", ref], capture_output=True, text=True, check=True)
    if accepted:
        assert proc.stdout.strip() == "match"


def test_postgres_image_contract_names_the_uid_the_module_owns_the_data_dirs_as():
    """The module prepares every Postgres data directory for one fixed uid, so
    a pinned image whose `postgres` user has another uid cannot open it. The
    documented contract must name the uid the chowns actually use."""
    owners = set()
    side_car_dirs = set()
    for path in (TPL, REPO / "scripts/ops/agnes-state-applier-bootstrap.service"):
        for m in re.finditer(r"chown -R (\d+):(\d+) (\S*postgres)\b", path.read_text()):
            owners.add((m.group(1), m.group(2)))
            side_car_dirs.add(m.group(3).rsplit("/", 1)[-1])
    applier = (REPO / "scripts/ops/agnes-state-applier.sh").read_text()
    m = re.search(r"stat -c '%u:%g' /data/postgres .*?!= \"(\d+):(\d+)\"", applier)
    assert m, "agnes-state-applier.sh must check the side-car data dir ownership"
    owners.add((m.group(1), m.group(2)))

    assert side_car_dirs == {"postgres", "dispatcher-postgres", "kai-agent-postgres"}
    assert len(owners) == 1, f"the Postgres data dirs disagree on their owner: {sorted(owners)}"
    (uid, gid) = owners.pop()
    assert uid == gid

    block = _variable_block((MODULE / "variables.tf").read_text(), "postgres_image")
    description = re.sub(r"\s+", " ", re.search(r"description = <<-EOT\n(.*?)\n\s*EOT\n", block, re.DOTALL).group(1))
    docs = re.sub(r"\s+", " ", (REPO / "docs/DEPLOYMENT.md").read_text())
    section = docs[docs.index("### Pinning the proxy and Postgres images") :]
    section = section[: section.index("### ", 4)]
    for where, text in (("postgres_image description", description), ("DEPLOYMENT.md", section)):
        assert f"uid {uid}" in text, f"{where} must state the uid {uid} the module owns the data dirs as"
        assert "Alpine variant" in text, f"{where} must require the Alpine variant of the official image"


def test_main_tf_forwards_both_variables_into_the_startup_script():
    body = (MODULE / "main.tf").read_text()
    assert re.search(r"^\s*caddy_image\s*=\s*var\.caddy_image$", body, re.MULTILINE)
    assert re.search(r"^\s*postgres_image\s*=\s*var\.postgres_image$", body, re.MULTILINE)


# --- startup script ---------------------------------------------------------


def test_unset_pins_write_no_env_lines_and_no_registry_auth():
    rendered = _render()
    for line in _env_lines(rendered):
        assert not line.startswith(("AGNES_CADDY_IMAGE=", "AGNES_POSTGRES_IMAGE=")), line
    assert REGISTRY_AUTH_BEGIN not in rendered


def test_pins_land_in_dot_env_once_each():
    lines = _env_lines(_render(caddy_image=CADDY_PIN, postgres_image=POSTGRES_PIN))
    assert lines.count(f"AGNES_CADDY_IMAGE={CADDY_PIN}") == 1
    assert lines.count(f"AGNES_POSTGRES_IMAGE={POSTGRES_PIN}") == 1


@pytest.mark.parametrize(
    ("caddy", "postgres", "present", "absent"),
    [
        (CADDY_PIN, "", "AGNES_CADDY_IMAGE=", "AGNES_POSTGRES_IMAGE="),
        ("", POSTGRES_PIN, "AGNES_POSTGRES_IMAGE=", "AGNES_CADDY_IMAGE="),
    ],
    ids=["caddy-only", "postgres-only"],
)
def test_each_pin_is_independent(caddy, postgres, present, absent):
    lines = _env_lines(_render(caddy_image=caddy, postgres_image=postgres))
    assert any(line.startswith(present) for line in lines)
    assert not any(line.startswith(absent) for line in lines)


def test_rendered_pinned_boot_script_is_valid_bash():
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not on PATH")
    rendered = _render_with_side_cars(caddy_image=CADDY_PIN, postgres_image=POSTGRES_PIN)
    proc = subprocess.run([bash, "-n"], input=rendered, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def _registry_auth_block(rendered: str) -> str:
    start = rendered.index(REGISTRY_AUTH_BEGIN)
    end = rendered.index(REGISTRY_AUTH_END, start)
    return rendered[start:end]


def test_registry_auth_precedes_the_first_compose_pull():
    rendered = _render(caddy_image=CADDY_PIN, postgres_image=POSTGRES_PIN)
    assert rendered.index(REGISTRY_AUTH_BEGIN) < rendered.index("docker compose $COMPOSE_PROFILES_ARG pull")


def _run_registry_auth(tmp_path: Path, rendered: str, gcloud_exit: int = 0) -> tuple[subprocess.CompletedProcess, list]:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "gcloud.log"
    stub = bindir / "gcloud"
    stub.write_text(f'#!/bin/bash\necho "$*" >> "{log}"\nexit {gcloud_exit}\n')
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    script = "set -euo pipefail\n" + _registry_auth_block(rendered) + "\necho BLOCK-DONE\n"
    proc = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        env={"PATH": f"{bindir}:/usr/bin:/bin"},
        timeout=30,
        check=False,
    )
    calls = log.read_text().splitlines() if log.exists() else []
    return proc, calls


def test_registry_auth_configures_only_artifact_registry_hosts(tmp_path):
    rendered = _render(caddy_image=CADDY_PIN, postgres_image=POSTGRES_PIN)
    proc, calls = _run_registry_auth(tmp_path, rendered)
    assert proc.returncode == 0 and "BLOCK-DONE" in proc.stdout, proc.stderr
    assert calls == ["auth configure-docker europe-west1-docker.pkg.dev --quiet"]


def test_registry_auth_failure_warns_instead_of_aborting_the_boot(tmp_path):
    rendered = _render(caddy_image="", postgres_image=f"us-docker.pkg.dev/example-project/mirror/postgres@{DIGEST}")
    proc, calls = _run_registry_auth(tmp_path, rendered, gcloud_exit=1)
    assert proc.returncode == 0 and "BLOCK-DONE" in proc.stdout, proc.stderr
    assert calls == ["auth configure-docker us-docker.pkg.dev --quiet"]
    assert "WARN: gcloud auth configure-docker us-docker.pkg.dev failed" in proc.stderr


# --- Datadog Postgres check -------------------------------------------------


@pytest.mark.parametrize(
    ("image", "matches"),
    [
        (POSTGRES_DEFAULT, True),
        (f"postgres@{DIGEST}", True),
        (f"registry.example/mirror/postgres@{DIGEST}", True),
        (POSTGRES_PIN, True),
        ("registry.example/mirror/postgres:16-alpine", True),
        ("redis:7-alpine", False),
        ("registry.example/mirror/postgres-exporter:1", False),
        (f"registry.example/mirror/caddy@{DIGEST}", False),
    ],
)
def test_datadog_pg_role_bootstrap_recognises_a_pinned_side_car(image, matches):
    """The role bootstrap picks side-cars by image reference; a digest pin
    must not silently drop the monitoring role."""
    m = re.search(r'case "\$image" in\n\s*(.+?)\) ;;\n', PG_ROLE_SCRIPT.read_text())
    assert m, "agnes-datadog-pg-role.sh must select side-cars with a case on $image"
    snippet = f'case "$1" in\n    {m.group(1)}) echo match ;;\n    *) echo skip ;;\nesac\n'
    proc = subprocess.run(["bash", "-c", snippet, "_", image], capture_output=True, text=True, check=True)
    assert proc.stdout.strip() == ("match" if matches else "skip")
