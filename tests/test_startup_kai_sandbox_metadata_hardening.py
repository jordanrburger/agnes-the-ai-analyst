"""Startup + upgrade hardening: cut the kai sandbox bridge off from the cloud
metadata server (169.254.169.254) at the host firewall.

A chat sandbox runs agent-authored code, and `agnes-kai-sandbox` is
deliberately NOT an internal bridge (the sandbox reaches the LLM broker and
package registries), so without a DOCKER-USER DROP it could read the VM's
service-account token and use every permission that identity has. Parallel to
``test_startup_container_metadata_hardening.py`` (hosted data apps) with one
difference: the logic lives in a shipped helper, ``scripts/ops/
agnes-metadata-harden.sh``, so agnes-auto-upgrade can re-apply it every tick
and a recreated network is covered again within a tick. The functional tests
execute the real helper against fake ``docker``/``iptables`` on PATH.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

HELPER = Path("scripts/ops/agnes-metadata-harden.sh")
TPL = Path("infra/modules/customer-instance/startup-script.sh.tpl")
UPGRADE = Path("scripts/ops/agnes-auto-upgrade.sh")

METADATA_IP = "169.254.169.254"
FAKE_SUBNET = "172.31.0.0/16"
NETWORK = "agnes-kai-sandbox"


def _write_fake(bin_dir: Path, name: str, body: str) -> None:
    p = bin_dir / name
    p.write_text("#!/usr/bin/env bash\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


def _run(
    tmp_path: Path,
    *,
    with_iptables: bool = True,
    rule_already_present: bool = False,
    subnet_output: str | None = None,
    network_exists: bool = True,
) -> subprocess.CompletedProcess:
    bash = shutil.which("bash")
    assert bash, "bash required"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    iptables_log = tmp_path / "iptables.log"
    docker_log = tmp_path / "docker.log"
    inspect_json = subnet_output if subnet_output is not None else f'  "Subnet": "{FAKE_SUBNET}"\n'
    inspect_rc = "0" if network_exists else "1"
    _write_fake(
        bin_dir,
        "docker",
        f'echo "$*" >> "{docker_log}"\n'
        'if [ "$1" = "network" ] && [ "$2" = "inspect" ]; then\n'
        f"  [ {inspect_rc} = 0 ] || exit 1\n"
        f"  cat <<'JSON'\n{inspect_json}\nJSON\n"
        "  exit 0\n"
        "fi\n"
        "exit 0\n",
    )
    if with_iptables:
        check_rc = "0" if rule_already_present else "1"
        _write_fake(
            bin_dir,
            "iptables",
            f'echo "$*" >> "{iptables_log}"\ncase "$1" in\n  -C) exit {check_rc};;\n  -I) exit 0;;\nesac\nexit 0\n',
        )
        path = f"{bin_dir}:{os.environ['PATH']}"
    else:
        real = shutil.which("grep")
        coreutils_dir = str(Path(real).parent) if real else "/usr/bin:/bin"
        path = f"{bin_dir}:{coreutils_dir}"
    return subprocess.run(
        [bash, str(HELPER), NETWORK, "kai sandbox"], capture_output=True, text=True, env={"PATH": path}, check=False
    )


# --- static -------------------------------------------------------------------


def test_helper_is_shipped_and_plain_bash():
    body = HELPER.read_text()
    assert os.access(HELPER, os.X_OK)
    assert "${" not in body.replace("${1:?", "").replace("${2:-", ""), (
        "no Terraform-looking interpolation in shipped bash"
    )
    assert "DOCKER-USER" in body and f'METADATA_IP="{METADATA_IP}"' in body
    assert '-s "$subnet"' in body and '-d "$METADATA_IP/32"' in body  # source-scoped, /32 host route
    assert "docker network create" not in body  # compose owns the network (labels)
    # Baked into the image beside the other host-side ops scripts.
    assert "/app/scripts/ops/agnes-metadata-harden.sh" in Path("Dockerfile").read_text()


def test_startup_applies_it_for_the_sandbox_bridge_only_when_the_gateway_is_on():
    tpl = TPL.read_text()
    begin = "# --- kai-sandbox-metadata-hardening begin"
    end = "# --- kai-sandbox-metadata-hardening end ---"
    assert "%{ if kai_sandbox_gateway_enabled ~}\n" + begin in tpl
    assert end + "\n%{ endif ~}" in tpl
    block = tpl[tpl.index(begin) : tpl.index(end)]
    assert '"$APP_DIR/scripts/ops/agnes-metadata-harden.sh" agnes-kai-sandbox "kai sandbox"' in block
    assert '|| echo "WARN:' in block  # never fails the boot
    # After `compose up` (the network exists) and after the data-apps block.
    assert tpl.index("# --- container-metadata-hardening end ---") < tpl.index(begin)
    assert tpl.index("docker compose $COMPOSE_PROFILES_ARG up -d") < tpl.index(begin)


def test_auto_upgrade_reapplies_it_every_tick():
    body = UPGRADE.read_text()
    assert '/opt/agnes/scripts/ops/agnes-metadata-harden.sh agnes-kai-sandbox "kai sandbox"' in body
    # Gated like every other gateway concern on the key, and on the helper
    # having landed (an older image without it must not error every tick).
    idx = body.index("agnes-metadata-harden.sh agnes-kai-sandbox")
    gate = body[body.rindex("\nif ", 0, idx) : idx]
    assert "KAI_SANDBOX_GATEWAY_KEY" in gate and "-x /opt/agnes/scripts/ops/agnes-metadata-harden.sh" in gate


# --- functional: the real helper against fake docker/iptables -------------------


def test_installs_drop_rule_when_absent(tmp_path):
    proc = _run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    log = (tmp_path / "iptables.log").read_text()
    assert f"-I DOCKER-USER -s {FAKE_SUBNET} -d {METADATA_IP}/32 -j DROP" in log
    assert "blocked" in proc.stderr


def test_idempotent_when_rule_present(tmp_path):
    proc = _run(tmp_path, rule_already_present=True)
    assert proc.returncode == 0, proc.stderr
    log = (tmp_path / "iptables.log").read_text()
    assert "-C DOCKER-USER" in log and "-I DOCKER-USER" not in log


def test_missing_network_is_fail_soft_and_never_created(tmp_path):
    proc = _run(tmp_path, network_exists=False)
    assert proc.returncode == 0, proc.stderr
    assert "does not exist yet" in proc.stderr
    assert "network create" not in (tmp_path / "docker.log").read_text()
    assert not (tmp_path / "iptables.log").exists()


def test_no_iptables_is_fail_soft(tmp_path):
    proc = _run(tmp_path, with_iptables=False)
    assert proc.returncode == 0, proc.stderr
    assert "iptables not found" in proc.stderr


def test_unresolvable_subnet_is_fail_soft(tmp_path):
    proc = _run(tmp_path, subnet_output="no subnet here")
    assert proc.returncode == 0, proc.stderr
    assert "could not resolve" in proc.stderr
    assert not (tmp_path / "iptables.log").exists()
