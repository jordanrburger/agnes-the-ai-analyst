"""Static contract for the chat-provider pin's Terraform → startup plumbing.

``chat_provider`` codifies which engine runs an instance's web-chat sessions
IN TERRAFORM: the per-VM module field writes ``AGNES_CHAT_PROVIDER`` into the
app ``.env``, and ``load_chat_config`` resolves env > instance.yaml >
"kai-agent".
Without it the provider choice lives only in the hand-edited instance.yaml
overlay on the data disk — which survives reboots and recreates but not a
fresh data disk, and is invisible in review.

Same read-the-template pattern as ``test_startup_experience_toggle.py``,
whose field this one mirrors — per-VM (dev-first rollout), empty default
writes NO env line (an ``AGNES_CHAT_PROVIDER=`` empty line is treated as
unset by the resolver, but writing it anyway would imply a pin that does not
exist), and the Terraform allowlist must track the app's boot allowlist in
``app/main.py`` so a typo fails the plan instead of refusing the ChatManager
at runtime on the VM.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _startup_template_vars import BASE_VARS
from _tf_template import render_template

MODULE = Path("infra/modules/customer-instance")
TPL = MODULE / "startup-script.sh.tpl"


def _object_type_blocks(body: str) -> list[str]:
    """Return the prod_instance + dev_instances object-type declarations."""
    blocks = []
    for var in ("prod_instance", "dev_instances"):
        m = re.search(rf'variable\s+"{var}"\s*\{{', body)
        assert m, f"variables.tf must declare {var}"
        depth, i = 1, m.end()
        while i < len(body) and depth:
            if body[i] == "{":
                depth += 1
            elif body[i] == "}":
                depth -= 1
            i += 1
        blocks.append(body[m.start() : i])
    return blocks


def test_tf_allowlist_matches_the_apps_boot_allowlist():
    """The Terraform validation and app/main.py's provider allowlist must
    accept the same set — a value the plan admits but boot refuses turns a
    typo into a VM whose every chat route 503s."""
    vbody = (MODULE / "variables.tf").read_text()
    tf_values = set(re.findall(r'contains\(\["", "docker", "kai-agent"\][^)]*chat_provider\)', vbody))
    assert len(tf_values) >= 1, "chat_provider allowlist validation missing"
    prod_block, dev_block = _object_type_blocks(vbody)
    assert "chat_provider" in prod_block and "chat_provider" in dev_block
    app_main = Path("app/main.py").read_text()
    assert 'not in ("docker", "kai-agent")' in app_main, (
        "app/main.py's provider allowlist changed — update the Terraform validation to match"
    )


def test_docker_provider_provisions_its_own_sandbox_runner():
    """``chat_provider = "docker"`` must provision the whole backing, not just
    the pin: web chat then runs its sessions as local containers created by the
    apps-runner sidecar, and the app REFUSES the ChatManager at boot when that
    sidecar or the sandbox image is missing. Before this, the sidecar plumbing
    hung off ``data_apps_enabled`` alone — so a TF-pinned docker provider came
    up with every chat route 503ing, which is exactly the state a pin is
    supposed to prevent."""
    body = (MODULE / "startup-script.sh.tpl").read_text()
    # APPS_RUNNER_TOKEN + DOCKER_GID prep and the `apps` compose profile are
    # shared with data apps and with the kai-agent engine's docker sandbox
    # backend — any one feature alone must render them.
    assert body.count('%{ if data_apps_enabled || chat_provider == "docker" || kai_sandbox_gateway_enabled ~}') == 2
    # ... but NOT the app-level data-apps switch: enabling one feature must not
    # surface the other. A docker-chat VM writes the two sidecar keys only.
    docker_env = body.index(
        '%{ if chat_provider == "docker" || kai_sandbox_gateway_enabled ~}', body.index("%{ if !data_apps_enabled ~}")
    )
    endif = body.index("%{ endif ~}", docker_env)
    block = body[docker_env:endif]
    assert "APPS_RUNNER_TOKEN=$APPS_RUNNER_TOKEN" in block
    assert "DOCKER_GID=$DOCKER_GID" in block
    # The env LINE, not the word — the block's comment names the key it
    # deliberately does not write.
    assert "\nAGNES_DATA_APPS_ENABLED=" not in block


def test_upgrade_tick_rebuilds_a_missing_sandbox_image_without_drift():
    """A failed boot build must self-heal within one tick, not wait for drift.

    The boot build is best-effort by design — it must not abort a VM boot — so
    a transient failure leaves the image missing, and the app refuses the
    ChatManager without it (every chat route 503s). The drift-gated refresh
    never fires on a no-change tick, so a stable VM would stay chat-less until
    something unrelated to chat happened to change. Mirrors the kai-agent
    engine's every-tick down-retry, and is gated the same way — on the image
    being ABSENT, so a healthy box does not extract the build context out of
    the app image every five minutes.
    """
    body = Path("scripts/ops/agnes-auto-upgrade.sh").read_text()
    call = '/opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh "$IMAGE"'
    # Two call sites now: the drift-branch refresh (a context that MOVED, which
    # an image-presence check cannot see) and this presence-gated self-heal.
    assert body.count(call) == 2
    guard = "if ! docker image inspect agnes-chat-sandbox:latest >/dev/null 2>&1; then"
    assert guard in body
    # The self-heal runs on EVERY tick, i.e. before the drift branch — which is
    # the whole point; ordering it after would inherit the gate it exists to
    # bypass.
    drift_branch = 'if [ "$IMAGE_DRIFT" = "1" ] || [ "$CONFIG_DRIFT" = "1" ]; then'
    assert body.index(guard) < body.index(drift_branch)
    # Both call sites stay best-effort: a failed rebuild must not abort the
    # tick and leave the config marker unwritten.
    assert body.count(f"{call} \\\n            || logger -t agnes-auto-upgrade") == 2


def _extract_shell_function(body: str, name: str) -> str:
    """Return the source of one brace-delimited shell function."""
    m = re.search(rf"^{re.escape(name)}\(\)\s*\{{$", body, re.MULTILINE)
    assert m, f"{name}() must be defined as its own function"
    depth, i = 1, m.end()
    while i < len(body) and depth:
        if body[i] == "{":
            depth += 1
        elif body[i] == "}":
            depth -= 1
        i += 1
    return body[m.start() : i]


def _fingerprint(ctx: Path) -> str:
    """Run the helper's own ``context_fingerprint`` over a directory."""
    fn = _extract_shell_function(
        Path("scripts/ops/agnes-chat-sandbox-image.sh").read_text(),
        "context_fingerprint",
    )
    out = subprocess.run(
        ["bash", "-c", f'set -uo pipefail\n{fn}\ncontext_fingerprint "$1"', "_", str(ctx)],
        capture_output=True,
        text=True,
        check=True,
    )
    digest = out.stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{64}", digest), f"not a sha256: {digest!r} {out.stderr}"
    return digest


@pytest.mark.skipif(shutil.which("sha256sum") is None, reason="needs coreutils sha256sum")
def test_sandbox_rebuild_keys_on_the_whole_context_not_just_the_dockerfile(tmp_path):
    """`docker build` reads the entire context, so the idempotency label has to
    fingerprint the entire context.

    Hashing only ``Dockerfile`` (the original shape) meant a build-affecting
    file COPY'd into the sandbox could be edited without moving the label —
    the helper would report "is current" and the VM would keep running a stale
    sandbox image across upgrades, silently diverging from the app release it
    is supposed to be pinned to.
    """
    ctx = tmp_path / "ctx"
    ctx.mkdir()
    (ctx / "Dockerfile").write_text("FROM scratch\nCOPY entrypoint.sh /\n")
    (ctx / "entrypoint.sh").write_text("#!/bin/sh\necho v1\n")
    base = _fingerprint(ctx)

    # Deterministic: same context, same digest.
    assert _fingerprint(ctx) == base

    # The regression: a non-Dockerfile, build-affecting edit must move it.
    (ctx / "entrypoint.sh").write_text("#!/bin/sh\necho v2\n")
    assert _fingerprint(ctx) != base

    # So must a newly added file, and a Dockerfile edit still does too.
    (ctx / "requirements.txt").write_text("ruff==0.1.0\n")
    with_added = _fingerprint(ctx)
    assert with_added != base
    (ctx / "Dockerfile").write_text("FROM scratch\nCOPY . /\n")
    assert _fingerprint(ctx) != with_added


# ---------------------------------------------------------------------------
# #2418 — split-horizon rails: AGNES_INTERNAL_URL for the docker provider.
# ---------------------------------------------------------------------------

_INTERNAL_BEGIN = "# --- agnes-internal-url begin"
_INTERNAL_END = "# --- agnes-internal-url end"


def _render(**overrides) -> str:
    variables = dict(BASE_VARS)
    # Datadog is off in this scenario and its args are not in BASE_VARS (same
    # as tests/test_startup_kai_agent_toggle.py::_render_engine).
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
    )
    variables.update(overrides)
    return render_template(TPL.read_text(), variables)


def _internal_url_block(rendered: str) -> str:
    start = rendered.index(_INTERNAL_BEGIN)
    end = rendered.index(_INTERNAL_END)
    return rendered[start:end]


def _run_block(block: str, app_dir: Path) -> str:
    """Execute the rendered derivation block and report AGNES_INTERNAL_URL_LINE.

    The block is the whole point of the change — a text assertion would pass
    on a version that preserves the wrong field or writes an unquoted value.
    """
    bash = shutil.which("bash")
    assert bash, "bash required"
    script = f'APP_DIR={app_dir!s}\n{block}\necho "LINE=$AGNES_INTERNAL_URL_LINE"\n'
    proc = subprocess.run([bash, "-c", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def test_docker_provider_writes_a_container_reachable_rails_url(tmp_path):
    """#2418: `SERVER_URL` is the PUBLIC origin, and under the secure default
    `chat.docker_egress_mode: none` the sandbox sits on an internal bridge
    that can reach neither a domain nor the VM's external IP — so a domain VM
    with `chat_provider = "docker"` had no working chat at all, and no way to
    express the fix from the module side (the `.env` heredoc is rewritten
    whole on every boot). The module now derives the internal address itself.
    """
    rendered = _render(chat_provider="docker")
    # Emitted into the .env heredoc, right next to the public origin.
    assert "$SERVER_URL_LINE\n$AGNES_INTERNAL_URL_LINE\nDATA_DIR=$DATA_MNT" in rendered
    out = _run_block(_internal_url_block(rendered), tmp_path)
    assert out == "LINE=AGNES_INTERNAL_URL=http://app:8000"
    # ...and the public origin is untouched: a domain VM keeps serving OAuth
    # redirects, magic links and the MCP issuer from https://<domain>.
    assert 'SERVER_URL="https://$DOMAIN"' in rendered


def test_an_operator_edited_internal_url_survives_the_boot_rewrite(tmp_path):
    """Same precedence SERVER_URL has: a hand-set value in the existing .env
    wins. A bare-host or unusual compose topology needs a different address
    (e.g. host.docker.internal), and the heredoc would otherwise clobber it on
    every reboot — which is exactly why the variable was unusable before."""
    (tmp_path / ".env").write_text(
        "SERVER_URL=https://agnes.example.com\nAGNES_INTERNAL_URL=http://host.docker.internal:8000\nDOMAIN=x\n"
    )
    out = _run_block(_internal_url_block(_render(chat_provider="docker")), tmp_path)
    assert out == "LINE=AGNES_INTERNAL_URL=http://host.docker.internal:8000"


def test_an_empty_persisted_internal_url_is_re_derived(tmp_path):
    """`AGNES_INTERNAL_URL=` is "unset", not an override — preserving it would
    write an empty line the app reads as absent and hand the sandbox the
    public origin again."""
    (tmp_path / ".env").write_text("AGNES_INTERNAL_URL=\n")
    out = _run_block(_internal_url_block(_render(chat_provider="docker")), tmp_path)
    assert out == "LINE=AGNES_INTERNAL_URL=http://app:8000"


@pytest.mark.parametrize("provider", ["", "kai-agent"])
def test_non_docker_providers_get_no_internal_url_line(tmp_path, provider):
    """The kai-agent engine's sandbox is a remote microVM that egresses from
    the public internet — a compose service name does not resolve there, and
    the app's own resolution keeps SERVER_URL first for it. Writing the line
    anyway would be dead config on every other VM."""
    rendered = _render(chat_provider=provider)
    assert "http://app:8000" not in _internal_url_block(rendered)
    out = _run_block(_internal_url_block(rendered), tmp_path)
    assert out == "LINE="


@pytest.mark.parametrize(
    "helper",
    [
        pytest.param(None, id="rendered-boot-syntax"),
        pytest.param("agnes-chat-sandbox-image.sh", id="sandbox-builder-refresh"),
        pytest.param("agnes-native-runtime-bundle.py", id="bundle-loader-refresh"),
    ],
)
def test_docker_boot_bash_boundary_and_native_builder_refresh(tmp_path, helper):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash unavailable")
    if helper is None:
        command = [bash, "-n"]
        rendered = _render(chat_provider="docker")
    else:
        if not shutil.which("sha256sum"):
            pytest.skip("needs coreutils sha256sum")
        resolver = Path("scripts/ops/agnes-compose-file.sh").resolve()
        target = tmp_path / "scripts/ops" / helper
        target.parent.mkdir(parents=True)
        target.write_text("original builder")
        command = [
            bash,
            "-c",
            '. "$1"; agnes_config_hash "$2"; printf %s "updated builder" > "$3"; agnes_config_hash "$2"',
            "_",
            str(resolver),
            str(tmp_path),
            str(target),
        ]
        rendered = None
    proc = subprocess.run(command, input=rendered, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    if helper is not None:
        before, after = proc.stdout.splitlines()
        assert before != after
