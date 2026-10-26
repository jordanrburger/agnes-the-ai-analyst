"""Static contract for maintenance.html delivery to running VMs.

Caddy's `handle_errors 502 503` block (Caddyfile) serves
`/caddy-static/maintenance.html` during an app-container recreate — but
`static/maintenance.html` was never shipped to `/opt/agnes/static/` on any
real VM: not baked into the Dockerfile's `/opt/agnes-host/` artifact set
(so a fresh boot never gets it), and not in `agnes-auto-upgrade.sh`'s
`CONFIG_FILES` (so an already-running VM never picks it up either). Users
saw a raw connection error instead of the friendly page during every
redeploy. Pins both delivery paths so this can't regress silently again.
"""

import re
from pathlib import Path

DOCKERFILE = Path("Dockerfile")
AUTO_UPGRADE = Path("scripts/ops/agnes-auto-upgrade.sh")


def test_dockerfile_bakes_maintenance_html_into_agnes_host():
    body = DOCKERFILE.read_text()
    assert "mkdir -p /opt/agnes-host/static" in body, (
        "Dockerfile must create /opt/agnes-host/static/ so the recursive "
        "docker cp on VM boot preserves the static/ subdirectory Caddy expects"
    )
    assert "cp /app/static/maintenance.html /opt/agnes-host/static/" in body, (
        "Dockerfile must COPY static/maintenance.html into "
        "/opt/agnes-host/static/ — otherwise a fresh VM boot never gets "
        "the maintenance page"
    )


def test_auto_upgrade_config_files_includes_maintenance_html():
    body = AUTO_UPGRADE.read_text()
    m = re.search(r"agnes_release_config_files\(\) \{\n\s*cat <<'LIST'\n(.*?)\nLIST", Path("scripts/ops/agnes-compose-file.sh").read_text(), re.DOTALL)
    assert m, "agnes-compose-file.sh must declare agnes_release_config_files"
    assert "static/maintenance.html" in m.group(1), (
        "CONFIG_FILES must include static/maintenance.html so a page-content "
        "edit propagates to already-running VMs (same rationale as Caddyfile)"
    )


def test_auto_upgrade_creates_parent_dir_before_extract():
    body = AUTO_UPGRADE.read_text()
    # The refresh loop must mkdir -p the destination's parent before the
    # docker-cp extraction writes its `.new` file there, since
    # static/maintenance.html introduces the first nested CONFIG_FILES path.
    m = re.search(r'for f in \$\(agnes_release_config_files\); do\n(.*?)\n\s*done', body, re.DOTALL)
    assert m, "could not find the CONFIG_FILES refresh loop"
    loop_body = m.group(1)
    assert 'mkdir -p "/opt/agnes/$(dirname "$f")"' in loop_body, (
        "refresh loop must mkdir -p the parent dir before extracting, or a "
        "nested CONFIG_FILES path (e.g. static/maintenance.html) fails on a "
        "VM where that subdirectory doesn't already exist"
    )
    assert loop_body.index("mkdir -p") < loop_body.index("extract_host_artifact"), (
        "mkdir -p must run BEFORE the extraction call in the loop"
    )


def test_tick_extracts_the_kai_e2b_key_sync_helper_outside_config_files():
    body = AUTO_UPGRADE.read_text()
    helper = "scripts/ops/agnes-kai-e2b-key-sync.sh"
    m = re.search(r"agnes_release_config_files\(\) \{\n\s*cat <<'LIST'\n(.*?)\nLIST", Path("scripts/ops/agnes-compose-file.sh").read_text(), re.DOTALL)
    assert m and helper not in m.group(1)
    assert f"extract_host_artifact {helper} " in body
    assert 'chmod 0755 "$KAI_E2B_KEY_SYNC"' in body
