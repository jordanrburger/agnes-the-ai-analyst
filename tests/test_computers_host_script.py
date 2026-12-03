from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "agnes-computers-host.sh"
TOOLS = ("systemctl", "incus", "docker", "apt-get", "curl", "getent")


def _run(tmp_path: Path, instance_yaml: str | None) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    app = tmp_path / "app"
    app.mkdir()
    (app / ".env").write_text("AGNES_TAG=stable\n")
    state = tmp_path / "state"
    state.mkdir()
    if instance_yaml is not None:
        (state / "instance.yaml").write_text(instance_yaml)
    tools = tmp_path / "bin"
    tools.mkdir()
    calls = tmp_path / "calls"
    for tool in TOOLS:
        stub = tools / tool
        stub.write_text(f"#!/bin/sh\necho {tool} >> {calls}\n")
        stub.chmod(0o755)
    env = {
        **os.environ,
        "AGNES_APP_DIR": str(app),
        "STATE_DIR": str(state),
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
    }
    result = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
    return result, app, calls


@pytest.mark.parametrize(
    "instance_yaml",
    ["features:\n  computers_enabled: false\n", "", None],
    ids=["computers-off", "empty-instance-file", "no-instance-file"],
)
def test_a_host_without_computers_on_is_left_alone(tmp_path, instance_yaml):
    result, app, calls = _run(tmp_path, instance_yaml)

    assert result.returncode == 0, result.stderr
    assert not calls.exists()
    assert (app / ".env").read_text() == "AGNES_TAG=stable\n"


DISK_TOOLS = {
    "timeout": 'shift; exec "$@"',
    "udevadm": "exit 0",
    "sleep": "exit 0",
    "dpkg-query": 'case "$*" in *Maintainer*) printf "Zabbly <info@zabbly.com>" ;; *) printf "incus installed ok\\nbtrfs-progs installed ok\\n" ;; esac',
    "blkid": 'case "$*" in *"-s UUID"*) echo disk-uuid ;; *) printf "%b" "$BLKID_OUT"; exit "$BLKID_RC" ;; esac',
    "unshare": 'printf "%b" "$LISTING"; exit "$MOUNT_RC"',
    "docker": 'echo "docker $*" >> "$CALLS"; case "$1" in ps) echo running ;; esac',
    "incus": r"""echo "incus $*" >> "$CALLS"
case "$*" in
  "query /1.0/storage-pools?recursion=1") echo "$POOLS" ;;
  "query /1.0/networks?recursion=1")
    if [ -f "$PID_FILE" ]; then status=Unavailable; else status=Created; fi
    echo "[{\"name\": \"incusbr0\", \"managed\": true, \"config\": {\"ipv4.address\": \"10.77.0.1/24\", \"ipv4.nat\": \"true\", \"ipv6.address\": \"none\"}, \"status\": \"$status\"}]" ;;
  "query /1.0/profiles/default") echo '{"devices": {"eth0": {"type": "nic", "network": "incusbr0"}}}' ;;
  "query /1.0/profiles") echo '[]' ;;
  "query /1.0") echo '{"config": {}, "environment": {"server_version": "6.0.7"}}' ;;
  "query /1.0/"*) echo '[]' ;;
  *recover/validate*) echo '{"DependencyErrors": ["a profile"], "UnknownVolumes": null}' ;;
  "storage create"*) exit 1 ;;
esac""",
}
INCUS_FOLDERS = "containers\\ncustom\\nimages\\nvirtual-machines\\n"
POOL_DISK = "TYPE=btrfs\\nLABEL=agnes\\n"


def _run_with_disk(
    tmp_path: Path,
    *,
    content: bytes | None = b"",
    blkid: tuple[str, int] = ("", 2),
    listing: str = INCUS_FOLDERS,
    mount_rc: int = 0,
    pools: str = "[]",
    marker: str | None = None,
    dnsmasq_pid: str | None = None,
    expected: bool = False,
) -> tuple[subprocess.CompletedProcess[str], list[str], Path]:
    for folder in ("app", "state", "bin", "incus"):
        (tmp_path / folder).mkdir()
    (tmp_path / "app" / ".env").write_text("COMPOSE_PROFILES=tls,computers\n")
    (tmp_path / "state" / "instance.yaml").write_text("features:\n  computers_enabled: true\n")
    disk = tmp_path / "disk"
    if content is not None:
        with disk.open("wb") as handle:
            handle.write(content)
            handle.truncate(70 * 1024 * 1024)
    if expected:
        (tmp_path / "expected").write_text("100\n")
    if pools != "[]":
        (tmp_path / "incus" / "database").mkdir()
    (tmp_path / "boot_id").write_text("boot\n")
    if marker is not None:
        (tmp_path / "computers").mkdir()
        (tmp_path / "computers" / "recovery").write_text(marker)
    for tool, body in DISK_TOOLS.items():
        stub = tmp_path / "bin" / tool
        stub.write_text(f"#!/bin/sh\n{body}\n")
        stub.chmod(0o755)
    pid_file = tmp_path / "incus" / "networks" / "incusbr0" / "dnsmasq.pid"
    pid_file.parent.mkdir(parents=True)
    if dnsmasq_pid is not None:
        pid_file.write_text(dnsmasq_pid)
        os.utime(pid_file, (0, 0))
    calls = tmp_path / "calls"
    env = {
        **os.environ,
        "PID_FILE": str(pid_file),
        "AGNES_APP_DIR": str(tmp_path / "app"),
        "AGNES_INCUS_DIR": str(tmp_path / "incus"),
        "AGNES_COMPUTERS_DISK": str(disk),
        "AGNES_COMPUTERS_DIR": str(tmp_path / "computers"),
        "AGNES_BOOT_ID_FILE": str(tmp_path / "boot_id"),
        "AGNES_COMPUTERS_DISK_EXPECTED": str(tmp_path / "expected"),
        "STATE_DIR": str(tmp_path / "state"),
        "CALLS": str(calls),
        "BLKID_OUT": blkid[0],
        "BLKID_RC": str(blkid[1]),
        "LISTING": listing,
        "MOUNT_RC": str(mount_rc),
        "POOLS": pools,
        "PATH": os.pathsep.join([str(tmp_path / "bin"), str(Path(sys.executable).parent), os.environ["PATH"]]),
    }
    result = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
    return result, calls.read_text().splitlines() if calls.exists() else [], tmp_path


def test_a_blank_computers_disk_asks_for_the_pool_without_force(tmp_path):
    _, calls, root = _run_with_disk(tmp_path)

    created = [call for call in calls if "storage create" in call]
    assert created == [f"incus storage create agnes btrfs source={root / 'disk'}"]


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ({"content": b"data"}, "not blank"),
        ({"content": b"\0" * (64 * 1024 * 1024 + 64) + b"_BHRfS_M"}, "not blank"),
        ({"content": b"\0" * (70 * 1024 * 1024 - 1) + b"x"}, "not blank"),
        ({"content": None, "expected": True}, "not attached"),
        (
            {
                "pools": '[{"name": "agnes", "status": "Created", "config": {"source": "/no/disk"}}]',
                "marker": "disk-uuid boot yes started\n",
            },
            "not on the Computers disk",
        ),
        ({"blkid": ("", 8)}, "cannot tell"),
        ({"blkid": ("", 127)}, "cannot tell"),
        ({"blkid": ("TYPE=ext4\\n", 0)}, "something other"),
        ({"blkid": ("PTTYPE=gpt\\n", 0)}, "something other"),
        ({"blkid": ("TYPE=btrfs\\nLABEL=backup\\n", 0)}, "something other"),
        ({"blkid": (POOL_DISK, 0), "listing": "photos\\n"}, "no Incus folder"),
        ({"blkid": (POOL_DISK, 0), "listing": "", "mount_rc": 32}, "cannot be mounted"),
        ({"pools": '[{"name": "agnes", "status": "Pending", "config": {}}]'}, "cut off"),
        ({"pools": '[{"name": "agnes", "status": "Unavailable", "config": {}}]'}, "cannot be used"),
        ({"pools": '[{"name": "agnes", "status": "Created", "config": {"source": "/no/disk"}}]'}, "cannot be used"),
        ({"content": None, "marker": "disk-uuid boot yes started\n"}, "not attached"),
        ({"marker": "another-uuid boot yes started\n"}, "not the one"),
    ],
    ids=[
        "unrecognised-data",
        "only-the-second-btrfs-superblock",
        "data-only-at-the-end",
        "expected-disk-not-attached",
        "recovery-with-another-pool",
        "ambiguous",
        "no-blkid",
        "ext4",
        "partition-table",
        "foreign-btrfs",
        "btrfs-without-incus-data",
        "unmountable",
        "pool-creation-cut-off",
        "pool-unavailable",
        "pool-whose-disk-was-pulled",
        "recovery-without-its-disk",
        "recovery-with-another-disk",
    ],
)
def test_a_computers_disk_that_is_not_understood_is_left_alone(tmp_path, case, reason):
    result, calls, _ = _run_with_disk(tmp_path, **case)

    assert result.returncode == 1
    assert reason in result.stderr
    assert not [call for call in calls if "storage create" in call or "recover" in call or "compose" in call]


def test_a_recovery_that_cannot_finish_keeps_its_marker_and_the_sidecar_down(tmp_path):
    result, calls, root = _run_with_disk(tmp_path, blkid=(POOL_DISK, 0))

    assert result.returncode != 0
    assert "a profile" in result.stderr
    assert (root / "computers" / "recovery").read_text() == "disk-uuid boot no started\n"
    assert (root / "app" / ".env").read_text() == "COMPOSE_PROFILES=tls\n"
    assert "docker rm -f agnes-computers-runner-1" in calls
    guarded = next(i for i, call in enumerate(calls) if '"boot.autostart": "false"' in call)
    validated = next(i for i, call in enumerate(calls) if "recover/validate" in call)
    assert guarded < validated
    assert not [call for call in calls if "recover/import" in call or "compose" in call]


@pytest.mark.parametrize("pid", ["", "1234\n"], ids=["empty", "written"])
def test_only_an_empty_dnsmasq_pid_is_removed_and_no_import_runs_without_the_network(tmp_path, pid):
    result, calls, root = _run_with_disk(tmp_path, marker="disk-uuid boot yes started\n", dnsmasq_pid=pid)

    kept = (root / "incus" / "networks" / "incusbr0" / "dnsmasq.pid").exists()
    validated = any("recover/validate" in call for call in calls)
    assert result.returncode != 0
    assert (kept, validated) == ((False, True) if pid == "" else (True, False))
    assert not any("recover/import" in call for call in calls)
    assert ("incusbr0 is in state Unavailable" in result.stderr) == (pid != "")
    assert (root / "computers" / "recovery").exists()


BUILD_IMAGE = SCRIPT.parents[1] / "dev" / "lab" / "build-image.sh"
FAKE_INCUS = r"""#!/bin/sh
S=__STATE__
echo "$*" >> "$S/calls"
case "$1" in
  list) [ -z "$2" ] || echo RUNNING ;;
  info) [ -f "$S/instances/$2" ] ;;
  delete) rm -f "$S/instances/$3" ;;
  init)
    if [ -f "$S/images/$(cat "$S/broken")" ]; then
      echo "Error: Failed instance creation: Error inserting volume into database: UNIQUE constraint failed" >&2
      exit 1
    fi
    : > "$S/images/0ba5e0000001"
    touch "$S/base/0ba5e0000001" "$S/instances/$3" ;;
  exec) case "$*" in *"cloud-init status"*) echo "status: done" ;; esac ;;
  publish) echo "$4" > "$S/images/9e1b00000001" ;;
  query)
    sep="["
    for f in "$S"/images/*; do
      fp=${f##*/}
      aliases="[]"; [ -s "$f" ] && aliases='[{"name":"named"}]'
      if [ -f "$S/base/$fp" ]; then
        cached=true; source='{"alias":"ubuntu/24.04/cloud","protocol":"simplestreams"}'
      else
        cached=false; source=null
      fi
      printf '%s{"fingerprint":"%s","cached":%s,"aliases":%s,"type":"container","update_source":%s}' \
        "$sep" "$fp" "$cached" "$aliases" "$source"
      sep=","
    done
    echo "]" ;;
  image)
    case "$2 $3" in
      "delete "*)
        if [ -f "$S/images/$3" ]; then rm "$S/images/$3"; else rm $(grep -lx "$3" "$S"/images/*) 2>/dev/null; fi ;;
      "alias list")
        for f in "$S"/images/*; do
          while read -r a; do echo "$a,${f##*/},CONTAINER,"; done < "$f"
        done ;;
      "alias delete") for f in "$S"/images/*; do grep -vx "$4" "$f" > "$f.t"; mv "$f.t" "$f"; done ;;
      "alias rename") for f in "$S"/images/*; do sed "s#^$4\$#$5#" "$f" > "$f.t"; mv "$f.t" "$f"; done ;;
    esac ;;
  storage) exit 1 ;;
esac
"""


def test_a_build_on_a_broken_cached_base_image_downloads_the_base_again(tmp_path):
    state = tmp_path / "incus"
    for folder in ("images", "base", "instances"):
        (state / folder).mkdir(parents=True)
    (state / "broken").write_text("abfe016001e3\n")
    (state / "images" / "abfe016001e3").write_text("")
    (state / "base" / "abfe016001e3").write_text("")
    (state / "images" / "5a1e00000001").write_text("agnes-computer/2026.47.0/container\n")
    (state / "images" / "0e7a00000001").write_text("")
    tools = tmp_path / "bin"
    tools.mkdir()
    incus = tools / "incus"
    incus.write_text(FAKE_INCUS.replace("__STATE__", str(state)))
    incus.chmod(0o755)
    cloud_init = tmp_path / "cloud-init.yaml"
    cloud_init.write_text("#cloud-config\n")
    env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}

    result = subprocess.run(
        ["bash", str(BUILD_IMAGE), "--container", "--version=2026.48.0", f"--cloud-init={cloud_init}"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    images = {path.name: path.read_text() for path in (state / "images").iterdir()}
    assert "abfe016001e3" not in images
    assert images["5a1e00000001"] == "agnes-computer/2026.47.0/container\n"
    assert images["0e7a00000001"] == ""
    assert images["9e1b00000001"] == "agnes-computer/2026.48.0/container\n"
    assert not any(line.startswith("storage") for line in (state / "calls").read_text().splitlines())
