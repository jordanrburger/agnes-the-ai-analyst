"""Static + functional contract for the embedded kai-agent engine's
Terraform → startup plumbing.

Mirrors ``test_startup_data_apps_toggle.py`` (the per-VM toggle contract) and
``test_startup_dispatcher_pg_password.py`` (the executable pg-password block).
Pins the infra contract so a rename or dropped template argument
can't silently break durable enablement:

* ``main.tf`` forwards ``each.value.kai_agent_enabled`` (per-VM) + the
  module-wide config into ``templatefile(...)``, and grants secretAccessor
  only when some instance enables the engine;
"""

import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _startup_template_vars import BASE_VARS  # noqa: E402
from _tf_template import render_template  # noqa: E402

MODULE = Path("infra/modules/customer-instance")
TPL = MODULE / "startup-script.sh.tpl"

BEGIN = "# --- kai-agent-pg-password begin"
END = "# --- kai-agent-pg-password end"


def test_main_tf_grants_secret_access_conditionally():
    body = (MODULE / "main.tf").read_text()
    # secretAccessor only when some instance enables the engine, and secrets
    # already granted via runtime_secret_env, runtime_secret_env_multiline OR
    # runtime_secrets are subtracted — the same (project, secret, role,
    # member) binding declared twice errors the apply.
    assert re.search(r"kai_agent_any_enabled\s*=\s*anytrue", body)
    assert "setsubtract" in body
    assert (
        "setunion(toset(keys(var.runtime_secret_env)), "
        "toset(keys(var.runtime_secret_env_multiline)), toset(var.runtime_secrets), "
        "local.dispatcher_secrets, local.per_instance_oauth_secrets)"
    ) in body
    assert re.search(r'"vm_kai_agent"\s*\{', body)
    # The VM must wait on the grant, or the boot-time fetch can 403 on IAM lag.
    assert "google_secret_manager_secret_iam_member.vm_kai_agent," in body


def test_auto_upgrade_tick_retries_a_downed_engine_every_tick():
    # The drift-gated recreate never fires on a no-change tick, so an engine
    # that failed at boot would stay down indefinitely without this: a
    # tolerant, ENGINE-TARGETED `up -d kai-agent` runs on every tick the
    # engine is found down, placed BEFORE the drift detection. Targeting the
    # service (not the full list) is load-bearing — a full-list up here would
    # recreate drifted app services and bypass the sync-defer guard. So is
    # the running-check gate: an unconditional up would re-run the one-shot
    # migrator (service_completed_successfully dependency) every 5 minutes
    # forever on a healthy box.
    body = Path("scripts/ops/agnes-auto-upgrade.sh").read_text()
    gate = body.index("ps -q --status running kai-agent")
    retry = body.index("up -d kai-agent >/dev/null")
    assert "retrying next tick" in body
    assert gate < retry < body.index("Drift-based change detection")
    # Role-split VMs: the rolling recreate never touches the engine and the
    # every-tick retry only starts a DOWN one, so the role-split branch must
    # recreate the engine itself or an image bump never lands via the tick.
    role_split_abort = body.index("role-split rolling recreate ABORTED")
    engine_after_rollout = body.index("up -d kai-agent", role_split_abort)
    assert engine_after_rollout < body.index('elif [[ ":$COMPOSE_FILE:"', role_split_abort)


def test_tpl_engine_services_are_bounded():
    body = TPL.read_text()
    # Caps + hardening, same posture as the app/scheduler caps and the
    # data-app container hardening: overridable ceilings via .env, and
    # no-new-privileges on every engine service.
    assert "mem_limit: $${KAI_AGENT_MEM_LIMIT:-2g}" in body
    assert "cpus: $${KAI_AGENT_CPUS:-1.0}" in body
    assert "mem_limit: $${KAI_AGENT_PG_MEM_LIMIT:-1g}" in body
    assert "pids_limit: 512" in body
    kai_yaml = body[body.index("<<'KAIYAML'") : body.index("\nKAIYAML")]
    assert kai_yaml.count("no-new-privileges:true") == 3


def test_overlay_service_names_are_disjoint_from_the_base_compose_file():
    """No service the engine overlay defines may share a name with one in
    ``docker-compose.yml``.

    Compose merges same-named services across the files in ``COMPOSE_FILE``
    and the later file inherits every key it does not itself restate. The
    local-dev stub used to be named ``kai-agent``, exactly like the overlay's
    engine, so the engine silently ran with the stub's
    ``command: python -m services.kai_engine_stub`` -- node died on
    ``Cannot find module '/app/python'``, the crash loop took the service out
    of compose DNS, and every turn failed with
    ``engine_error -- [Errno -3] Temporary failure in name resolution``.
    Naming a service on the ``up`` command line auto-activates its profiles,
    so the stub's ``profiles:`` gate did not prevent any of it.

    The paired assertion lives in
    ``tests/test_kai_engine_stub.py::test_stub_does_not_squat_the_real_engine_service_name``;
    this side catches a NEW dev-only service landing on a name the overlay
    already uses.
    """
    body = TPL.read_text()
    kai_yaml = body[body.index("<<'KAIYAML'") : body.index("\nKAIYAML")]
    overlay = set(re.findall(r"^  ([a-z0-9-]+):$", kai_yaml, re.M))
    assert overlay, "could not parse the overlay's service names"

    base = set(re.findall(r"^  ([a-z0-9-]+):$", Path("docker-compose.yml").read_text(), re.M))
    collisions = overlay & base
    assert not collisions, (
        f"overlay service name(s) {sorted(collisions)} also exist in docker-compose.yml; "
        "compose merges them and the overlay inherits keys it never set"
    )


# --- functional: the marker-delimited pg-password block, executed verbatim ---


def _password_block() -> str:
    tpl = TPL.read_text()
    m = re.search(re.escape(BEGIN) + r".*?\n(.*?)" + re.escape(END), tpl, re.DOTALL)
    assert m, (
        "startup-script.sh.tpl must contain the marker-delimited "
        f"kai-agent-pg-password block ({BEGIN!r} ... {END!r}) — the "
        "functional tests below execute it"
    )
    block = m.group(1)
    assert "${" not in block and "%{" not in block, (
        "kai-agent-pg-password block must not use Terraform interpolation "
        "('${' / '%{'); keep it plain bash so tests execute the shipped code "
        "verbatim"
    )
    return block


def _run_block(
    tmp_path: Path, env_content: str | None = None, keyfile_content: str | None = None
) -> tuple[str, Path, Path]:
    """Execute the template's kai-agent-pg-password block against a sandbox.

    Returns (captured KAI_AGENT_PG_PASSWORD value, keyfile path, .env path).
    """
    bash = shutil.which("bash")
    assert bash, "bash required"
    app_dir = tmp_path / "app"
    data_mnt = tmp_path / "data"
    app_dir.mkdir(exist_ok=True)
    data_mnt.mkdir(exist_ok=True)
    if env_content is not None:
        (app_dir / ".env").write_text(env_content)
    keyfile = data_mnt / "state" / "kai-agent-pg-password"
    if keyfile_content is not None:
        keyfile.parent.mkdir(parents=True, exist_ok=True)
        keyfile.write_text(keyfile_content)
    script = (
        "set -euo pipefail\n"
        f'APP_DIR="{app_dir}"\n'
        f'DATA_MNT="{data_mnt}"\n' + _password_block() + '\nprintf "%s" "$KAI_AGENT_PG_PASSWORD"\n'
    )
    proc = subprocess.run([bash, "-c", script], capture_output=True, text=True)
    assert proc.returncode == 0, f"kai-agent-pg-password block failed: {proc.stderr}"
    return proc.stdout, keyfile, app_dir / ".env"


def test_fresh_boot_mints_password_and_persists_it(tmp_path):
    password, keyfile, _ = _run_block(tmp_path)
    assert password, "a password must be minted"
    assert keyfile.read_text().strip() == password
    mode = stat.S_IMODE(keyfile.stat().st_mode)
    assert mode == 0o600, f"keyfile must be 0600, got {oct(mode)}"


def test_keyfile_is_not_inside_the_postgres_data_dir(tmp_path):
    """postgres:16-alpine's initdb aborts on first boot if PGDATA (bind-mounted
    from $DATA_MNT/kai-agent-postgres) contains anything but "lost+found" —
    the keyfile must live outside that directory or the engine DB never
    starts on a fresh machine."""
    _, keyfile, _ = _run_block(tmp_path)
    pgdata = tmp_path / "data" / "kai-agent-postgres"
    assert pgdata not in keyfile.parents and keyfile != pgdata, (
        f"keyfile {keyfile} must not live inside the Postgres data dir {pgdata}"
    )


def test_reboot_preserves_existing_keyfile(tmp_path):
    """A VM reboot (data disk persists) must not re-mint the password —
    doing so would desync it from the already-initialized engine database."""
    existing = "existing-hex-password"
    password, keyfile, _ = _run_block(tmp_path, keyfile_content=existing + "\n")
    assert password == existing
    assert keyfile.read_text().strip() == existing


def test_hand_added_env_password_is_adopted_into_keyfile(tmp_path):
    """A password already present in .env (e.g. hand-provisioned before the
    module rollout) is adopted into the durable keyfile rather than being
    clobbered by a fresh mint."""
    existing = "legacy-env-password"
    env = f"JWT_SECRET_KEY=x\nKAI_AGENT_PG_PASSWORD={existing}\nDATA_DIR=/data\n"
    password, keyfile, _ = _run_block(tmp_path, env_content=env)
    assert password == existing
    assert keyfile.read_text().strip() == existing


def test_keyfile_wins_over_env(tmp_path):
    """VM recreate: the boot disk's .env is freshly templated (or stale) —
    the persistent-disk keyfile paired with the surviving engine DB must
    take precedence, or the engine can no longer authenticate to it."""
    file_password = "data-disk-password"
    env_password = "stale-boot-disk-password"
    password, _, _ = _run_block(
        tmp_path,
        env_content=f"KAI_AGENT_PG_PASSWORD={env_password}\n",
        keyfile_content=file_password + "\n",
    )
    assert password == file_password


def test_two_runs_are_stable(tmp_path):
    first, keyfile, _ = _run_block(tmp_path)
    second, _, _ = _run_block(tmp_path, keyfile_content=keyfile.read_text())
    assert first == second


# --- kai_sandbox_backend = "docker": the engine's chat sandboxes as local containers ---


def test_main_tf_forwards_and_validates_the_sandbox_backend():
    body = (MODULE / "main.tf").read_text()
    assert re.search(r"kai_sandbox_backend\s*=\s*each\.value\.kai_sandbox_backend", body)
    assert re.search(r"kai_sandbox_image\s*=\s*var\.kai_sandbox_image", body)
    # Plan-time: only the two known values; a gateway (explicit, or implied by
    # the docker backend) needs an engine + an image; docker + gateway=false is
    # a contradiction.
    assert 'contains(["e2b", "docker"], each.value.kai_sandbox_backend)' in body
    assert 'coalesce(each.value.kai_sandbox_gateway_enabled, each.value.kai_sandbox_backend == "docker")' in body
    assert 'each.value.kai_agent_enabled && var.kai_sandbox_image != ""' in body
    assert '!(each.value.kai_sandbox_backend == "docker" && each.value.kai_sandbox_gateway_enabled == false)' in body
    # The template receives the RESOLVED gateway flag.
    assert (
        'kai_sandbox_gateway_enabled = each.value.kai_sandbox_gateway_enabled == null ? each.value.kai_sandbox_backend == "docker" : each.value.kai_sandbox_gateway_enabled'
        in body
    )


def test_the_warm_pool_is_a_per_vm_field_on_both_instance_types():
    """A pool nothing reads is a memory ceiling an operator believes they set,
    so the size is a per-VM field guarded at plan time — and it has to exist on
    both instance object types or one VM shape cannot set it at all."""
    body = Path("infra/modules/customer-instance/variables.tf").read_text()
    assert len(re.findall(r"kai_sandbox_warm_pool\s*=\s*optional\(number, 0\)", body)) == 2

    main = Path("infra/modules/customer-instance/main.tf").read_text()
    assert "kai_sandbox_warm_pool = each.value.kai_sandbox_warm_pool" in main
    # Refused when the gateway that would read it is not running, and refused
    # for a fractional or negative count.
    assert "each.value.kai_sandbox_warm_pool == 0 || coalesce(" in main
    assert "floor(each.value.kai_sandbox_warm_pool) == each.value.kai_sandbox_warm_pool" in main
    # 64 is the gateway's own ceiling, and `_env_float` falls back to the
    # DEFAULT outside its range — so an over-large value would not clamp, it
    # would silently run no pool at all. Refused where the operator can see it.
    assert "each.value.kai_sandbox_warm_pool <= 64" in main
    gateway = Path("services/apps_runner/kai_sandbox_gateway.py").read_text()
    assert 'KAI_SANDBOX_WARM_POOL", 0, minimum=0, maximum=64' in gateway, (
        "the plan-time bound above mirrors the gateway's; move both together"
    )


def test_compose_attaches_the_sidecar_to_the_sandbox_bridge():
    body = Path("docker-compose.yml").read_text()
    # The gateway reaches each sandbox's envd by IP on a bridge the sidecar
    # must itself be on; the network is compose-owned (the sidecar refuses to
    # create one it would not be attached to), and it is NOT internal.
    #
    # `agnes-apps` is deliberately absent: the sidecar reaches the containers
    # it manages through the Docker socket and opens no socket to one, so
    # being on the apps' bridge only let an app reach the process holding that
    # socket (TEAG-138).
    assert "networks: [default, agnes-kai-sandbox]" in body
    assert "  agnes-kai-sandbox:\n    name: agnes-kai-sandbox\n" in body
    assert "- KAI_SANDBOX_NETWORK=agnes-kai-sandbox" in body
    assert "- KAI_SANDBOX_GATEWAY_KEY=${KAI_SANDBOX_GATEWAY_KEY:-}" in body
    assert "- KAI_SANDBOX_IMAGE=${KAI_SANDBOX_IMAGE:-}" in body


def _render_engine(**overrides) -> str:
    variables = dict(BASE_VARS)
    variables.update(
        enable_datadog=False,
        datadog_api_key_secret="",
        datadog_agent_version="",
        datadog_files_b64={},
        otel_collector_enabled=False,
        otel_collector_config_b64="",
        otel_collector_version="",
        otel_collector_deb_sha256="",
        otel_collector_token_secret="",
        kai_agent_enabled=True,
        kai_agent_image="example.registry/kai-agent:1",
        kai_agent_jwt_secret="kai-host-jwt-secret",
    )
    variables.update(overrides)
    # main.tf resolves the gateway flag from the backend unless pinned.
    if "kai_sandbox_gateway_enabled" not in overrides:
        variables["kai_sandbox_gateway_enabled"] = variables["kai_sandbox_backend"] == "docker"
    return render_template(TPL.read_text(), variables)


# The GATEWAY half — rendered whenever the gateway is on, whichever backend
# new chats get (SANDBOX_BACKEND_DEFAULT is asserted separately).
DOCKER_BACKEND_LINES = (
    "SANDBOX_KEBOOLA_API_URL=http://apps-runner:8600/e2b",
    "SANDBOX_KEBOOLA_API_KEY=$KAI_SANDBOX_GATEWAY_KEY",
    "SANDBOX_KEBOOLA_TEMPLATE=kai",
    "KAI_SANDBOX_GATEWAY_KEY=$KAI_SANDBOX_GATEWAY_KEY",
    "KAI_SANDBOX_IMAGE=example.registry/kai-sandbox:1",
    'docker pull "example.registry/kai-sandbox:1"',
    'COMPOSE_PROFILES_ARG="$COMPOSE_PROFILES_ARG --profile apps"',
    "APPS_RUNNER_TOKEN=$APPS_RUNNER_TOKEN",
)


def test_rendered_docker_backend_boot_wires_engine_sidecar_and_profile():
    rendered = _render_engine(kai_sandbox_backend="docker", kai_sandbox_image="example.registry/kai-sandbox:1")
    for line in DOCKER_BACKEND_LINES:
        assert line in rendered, line
    assert "SANDBOX_BACKEND_DEFAULT=keboola" in rendered
    # The sandbox bridge is cut off from the cloud metadata server at boot.
    assert '"$APP_DIR/scripts/ops/agnes-metadata-harden.sh" agnes-kai-sandbox "kai sandbox"' in rendered
    kai_env = rendered[rendered.index('cat > "$KAI_DIR/.env" <<KAIENVEOF') : rendered.index("\nKAIENVEOF")]
    assert "E2B_API_KEY=" not in kai_env
    # Not a data-apps VM: the sidecar runs, the feature does not.
    assert "AGNES_DATA_APPS_ENABLED=true" not in rendered
    assert rendered.count("APPS_RUNNER_TOKEN=$APPS_RUNNER_TOKEN") == 1
    bash = shutil.which("bash")
    if bash:
        proc = subprocess.run([bash, "-n"], input=rendered, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr


def test_rendered_rollback_keeps_the_gateway_for_chats_already_on_it():
    """kai_sandbox_backend back to e2b, gateway kept: new chats go to E2B, the
    engine can still reach every chat whose sandbox is a local container."""
    rendered = _render_engine(
        kai_sandbox_backend="e2b", kai_sandbox_gateway_enabled=True, kai_sandbox_image="example.registry/kai-sandbox:1"
    )
    for line in DOCKER_BACKEND_LINES:
        assert line in rendered, line
    assert "SANDBOX_BACKEND_DEFAULT=keboola" not in rendered
    assert 'agnes-metadata-harden.sh" agnes-kai-sandbox' in rendered


TEMPLATE_BUILD = "run --rm --no-deps -T -w /app/apps/kai-agent kai-agent"
E2B_KEY = "e2b_0123456789abcdef0123456789abcdef01234567"


def _template_block(rendered: str) -> str:
    m = re.search(
        r"^ *docker compose \$COMPOSE_PROFILES_ARG " + re.escape(TEMPLATE_BUILD) + r".*?>&2\n", rendered, re.M | re.S
    )
    assert m, "an e2b-backend engine boot must build the sandbox template"
    return m.group(0)


def test_only_an_e2b_backend_engine_boot_builds_the_sandbox_template():
    assert TEMPLATE_BUILD in _render_engine(kai_sandbox_backend="e2b")
    assert TEMPLATE_BUILD in _render_engine(kai_sandbox_backend="e2b", kai_sandbox_gateway_enabled=True)
    assert TEMPLATE_BUILD not in _render_engine(
        kai_sandbox_backend="docker", kai_sandbox_image="example.registry/kai-sandbox:1"
    )
    assert TEMPLATE_BUILD not in _render_engine(kai_agent_enabled=False)
    rendered = _render_engine()
    pull = rendered.index("pull kai-agent kai-agent-migrate kai-agent-pg")
    assert pull < rendered.index(TEMPLATE_BUILD) < rendered.index("up -d kai-agent", pull)
    engine_service = rendered[rendered.index("\n  kai-agent:\n") : rendered.index("\n  kai-agent-migrate:\n")]
    assert "env_file: /opt/agnes/kai-agent/.env" in engine_service


def _run_template_block(tmp_path: Path, key: str, npm_exit: int = 0):
    bash = shutil.which("bash")
    assert bash, "bash required"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    docker = bin_dir / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "docker %s\\n" "$*" >> "{calls}"\n'
        'while [ "$1" != "-c" ]; do shift; done\n'
        'exec sh -c "$2"\n'
    )
    npm = bin_dir / "npm"
    npm.write_text(f'#!/usr/bin/env bash\nprintf "npm %s\\n" "$*" >> "{calls}"\nexit {npm_exit}\n')
    for tool in (docker, npm):
        tool.chmod(0o755)
    script = f'set -euo pipefail\nPATH="{bin_dir}:$PATH"\nCOMPOSE_PROFILES_ARG=""\n' + _template_block(_render_engine())
    proc = subprocess.run(
        [bash, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "E2B_API_KEY": key},
    )
    return proc, calls.read_text() if calls.exists() else ""


def test_the_template_build_runs_inside_the_engine_and_never_carries_the_key(tmp_path):
    proc, calls = _run_template_block(tmp_path, E2B_KEY)
    assert proc.returncode == 0, proc.stderr
    assert calls.startswith("docker compose " + TEMPLATE_BUILD + " sh -c ")
    assert calls.endswith("npm run e2b:build:prod\n")
    assert E2B_KEY not in calls + proc.stdout + proc.stderr


def test_a_failed_template_build_does_not_fail_the_boot(tmp_path):
    proc, calls = _run_template_block(tmp_path, E2B_KEY, npm_exit=1)
    assert proc.returncode == 0, proc.stderr
    assert calls.endswith("npm run e2b:build:prod\n")
    assert "could not build its E2B sandbox template" in proc.stderr
    assert E2B_KEY not in calls + proc.stdout + proc.stderr


def test_no_template_build_without_a_real_key_in_the_engine_env(tmp_path):
    proc, calls = _run_template_block(tmp_path, "placeholder-not-in-use")
    assert proc.returncode == 0, proc.stderr
    assert "\nnpm " not in calls
    assert "is not an e2b_ key" in proc.stderr
    assert "placeholder-not-in-use" not in calls + proc.stdout + proc.stderr


def test_rendered_engine_boot_writes_the_vault_e2b_key_before_the_pull():
    rendered = _render_engine(kai_sandbox_backend="e2b")
    export = rendered.index('export COMPOSE_FILE="$KAI_FULL_COMPOSE_FILE"')
    sync = rendered.index('agnes-kai-e2b-key-sync.sh" boot $COMPOSE_PROFILES_ARG')
    pull = rendered.index("pull kai-agent kai-agent-migrate kai-agent-pg")
    assert export < sync < pull
    fallback = rendered.index(
        'printf \'\\n%s\\n%s\\n%s\\n\' "# BEGIN agnes-vault-e2b-key" "E2B_API_KEY=not-configured" '
        '"# END agnes-vault-e2b-key" >> "$KAI_DIR/.env"'
    )
    assert sync < fallback < pull
    assert '|| { echo "WARN: could not write the kai-agent E2B key from the vault"' in rendered[sync:fallback]


def test_the_placeholder_fallback_keeps_an_env_file_without_a_trailing_newline_intact(tmp_path):
    rendered = _render_engine(kai_sandbox_backend="e2b")
    start = rendered.index("printf '\\n%s\\n%s\\n%s\\n' \"# BEGIN agnes-vault-e2b-key\"")
    line = rendered[start : rendered.index("\n", start)].split(" >> ", 1)[0]
    env_file = tmp_path / ".env"
    env_file.write_text("A=1\nSANDBOX_BACKEND_DEFAULT=e2b")
    proc = subprocess.run(
        [shutil.which("bash"), "-c", f'KAI_DIR="{tmp_path}"; {line} >> "$KAI_DIR/.env"'],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert env_file.read_text().splitlines() == [
        "A=1",
        "SANDBOX_BACKEND_DEFAULT=e2b",
        "# BEGIN agnes-vault-e2b-key",
        "E2B_API_KEY=not-configured",
        "# END agnes-vault-e2b-key",
    ]
