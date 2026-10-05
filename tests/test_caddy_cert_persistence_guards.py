"""Nothing may hand Caddy's private keys to the application's uid.

`docker-compose.host-mount.yml` binds the host `/data/caddy` at Caddy's
`/data`, so a deployed VM keeps its Let's Encrypt certificate — and the ACME
account key — across a VM replacement. That directory is now the most sensitive
thing on the data disk, and the same data disk is bind-mounted into the
application container, which runs as uid 999.

Two mechanisms currently keep the keys root-only, and both are one edit away
from not doing so: the module's startup script, which pre-creates the directory
`0700 root:root` and excludes it from its boot-time `chown -R 999:999`, and
`scripts/ops/agnes-auto-upgrade.sh`, which chowns a fixed list of data
directories to the image's runtime uid on every image change. These are static
assertions over both files.
"""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TPL = REPO / "infra/modules/customer-instance/startup-script.sh.tpl"
AUTO_UPGRADE = REPO / "scripts/ops/agnes-auto-upgrade.sh"


def _boot_chown_command(body: str) -> str:
    """The `find $DATA_MNT -maxdepth 1 ... -exec chown -R 999:999` command,
    line continuations included."""
    m = re.search(
        r'find "\$DATA_MNT" -mindepth 1 -maxdepth 1 \\\n(?:.*\\\n)*.*-exec chown -R 999:999 \{\} \+',
        body,
    )
    assert m, "expected the boot-time recursive chown over $DATA_MNT in startup-script.sh.tpl"
    return m.group(0)


def test_startup_script_keeps_caddy_root_only():
    """The module pre-creates /data/caddy as 0700 root:root and keeps it out
    of the recursive chown that runs on EVERY boot.

    The exclusion is the load-bearing half. Without it the directory is
    created correctly and then the *second* boot walks it with
    `chown -R 999:999`, handing every private key to the uid the application
    container runs as — the same mistake this script already made once with
    the Postgres data directory, which is why the exclusion list exists.
    """
    body = TPL.read_text()

    mkdir_line = re.search(r'^\s*mkdir -p "\$DATA_MNT/state".*$', body, re.MULTILINE)
    assert mkdir_line, "expected the data-disk mkdir in startup-script.sh.tpl"
    assert '"$DATA_MNT/caddy"' in mkdir_line.group(0), (
        "startup-script.sh.tpl must pre-create $DATA_MNT/caddy in the data-disk mkdir — "
        "left to Docker it is created 0755 and the keys are readable by anything on the host"
    )

    assert "! -name caddy" in _boot_chown_command(body), (
        "caddy must be in the exclusion list of the boot-time `chown -R 999:999` over $DATA_MNT — "
        "otherwise the next reboot hands the Let's Encrypt private keys to uid 999"
    )

    assert 'chown -R 0:0 "$DATA_MNT/caddy"' in body, (
        "$DATA_MNT/caddy must be chowned recursively to root — the recursion repairs a disk an "
        "earlier boot (or an older module) already exposed"
    )
    assert 'chmod 700 "$DATA_MNT/caddy"' in body, "$DATA_MNT/caddy must be mode 700"


def test_auto_upgrade_never_chowns_caddy_storage():
    """The whole design rests on /data/caddy sitting outside $STATE_DIR.

    On every image change `agnes-auto-upgrade.sh` runs
    `chown -R "$IMAGE_UIDGID"` over a fixed list — `$STATE_DIR`,
    /data/extracts, /data/analytics, /data/tmp — where `$IMAGE_UIDGID` is the
    application image's runtime user (uid 999). `STATE_DIR` defaults to
    `/data/state`, so `/data/caddy` is outside every entry and the keys are
    safe.

    If `/data/caddy` is ever added to that loop, or `STATE_DIR` is ever
    re-pointed at `/data` so that `/data/caddy` falls inside it, the next
    image upgrade silently chowns the Let's Encrypt private keys to uid 999 —
    the uid of a container that bind-mounts the host `/data`. No certificate
    changes, no error is logged, and nothing else in the repository states
    this invariant. Hence this test.

    (The flat layout's equivalent path *does* sit under its `STATE_DIR`, which
    is one of the two reasons `docker-compose.flat-mount.yml` is deliberately
    left out of this change.)
    """
    body = AUTO_UPGRADE.read_text()

    m = re.search(r"^\s*for d in (?P<list>.+?); do\n(?P<loop>.*?)^\s*done$", body, re.MULTILINE | re.DOTALL)
    assert m, "expected the image-change chown loop in agnes-auto-upgrade.sh"
    assert 'chown -R "$IMAGE_UIDGID"' in m.group("loop"), (
        "the matched loop is not the image-change chown loop any more — re-point this guard"
    )
    assert "/data/caddy" not in m.group("list"), (
        "/data/caddy must never join the auto-upgrade chown list: it would hand the Let's Encrypt "
        "private keys to the application's uid on the next image change"
    )

    assert 'STATE_DIR="${STATE_DIR:-/data/state}"' in body, (
        "STATE_DIR must still default to /data/state — a default of /data would pull /data/caddy "
        "into the chown loop above"
    )
