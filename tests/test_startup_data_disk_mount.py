"""Persistent data-disk preparation in the customer-instance startup script.

The block decides the fate of the disk holding an instance's entire state, and
it runs on every boot. Two contracts are pinned here.

**What is already on the disk decides whether it gets formatted, and that
decision fails closed.** ``mkfs`` runs only on a device ``blkid`` recognises
nothing at all on. An exact filesystem TYPE of ``ext4`` is mounted as-is;
anything else — another filesystem, a LUKS container, a partition table
holding the ext4 inside a partition, a probe that could not be run — aborts
the boot rather than being silently overwritten. A substring match over
blkid's whole output would read a mere ``LABEL`` as a filesystem and every
non-match as a fresh disk.

**Growing ``data_disk_gb`` is an in-place disk update:** the device gets bigger
and the VM keeps running. Nothing then grew the ext4 filesystem on it, so the
application kept seeing the original size forever — and a replaced VM
inherited it too, because the replacement finds an existing ext4, skips
``mkfs`` and used to stop there. The block therefore reconciles the filesystem
with the device on every boot, best-effort: a ``resize2fs`` that fails does not
cost the VM its boot, since the filesystem is then merely as big as it was
before.

The functional tests extract the marker-delimited block from the template and
execute it under bash with the disk tools stubbed onto ``PATH``, so they
exercise the real shell code rather than a re-implementation of it.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

TPL = Path(__file__).resolve().parents[1] / "infra/modules/customer-instance/startup-script.sh.tpl"

BEGIN = "# --- data-disk-mount begin"
END = "# --- data-disk-mount end"

# The disk tools the block reaches for, stubbed so the tests never touch a
# real device. Each stub appends its own invocation, arguments included, to
# $CALLS, so a test can assert which ran, against what, and in what order —
# the ordering is the point for resize2fs, which has to follow the mount.
# `mkdir` and `grep` are left real: both stay inside the sandbox. `blkid` gets
# a stub of its own below, because the block's format decision hangs on what
# it reports and on how it exits.
STUBS = ("mkfs.ext4", "mount", "mountpoint", "resize2fs")

# blkid, faithful enough for the decision under test: it answers `-s TAG`
# queries from $BLKID_TAGS/<TAG>, exits 2 when the tag is unset (its real
# "nothing recognised here"), and still answers a bare `blkid DEV` with the
# TAG="value" line that a substring match would have been reading.
BLKID_STUB = """#!/bin/bash
echo "blkid $*" >> "$CALLS"
if [ -n "$BLKID_FORCE_EXIT" ]; then exit "$BLKID_FORCE_EXIT"; fi
tag=""
want=0
for arg in "$@"; do
    if [ "$want" = 1 ]; then tag="$arg"; want=0; continue; fi
    if [ "$arg" = "-s" ]; then want=1; fi
done
if [ -n "$tag" ]; then
    if [ -e "$BLKID_TAGS/$tag" ]; then cat "$BLKID_TAGS/$tag"; echo; exit 0; fi
    exit 2
fi
pairs=""
for f in "$BLKID_TAGS"/*; do
    [ -e "$f" ] || continue
    pairs="$pairs $(basename "$f")=\\"$(cat "$f")\\""
done
if [ -z "$pairs" ]; then exit 2; fi
echo "$BLKID_DEV:$pairs"
exit 0
"""


def _block() -> str:
    tpl = TPL.read_text()
    m = re.search(re.escape(BEGIN) + r".*?\n(.*?)" + re.escape(END), tpl, re.DOTALL)
    assert m, (
        "startup-script.sh.tpl must contain the marker-delimited data-disk-mount "
        f"block ({BEGIN!r} ... {END!r}) — the functional tests below execute it"
    )
    block = m.group(1)
    # The block must be plain bash — no Terraform interpolation sequences —
    # so the test executes exactly what ships in the template.
    assert "${" not in block and "%{" not in block, (
        "data-disk-mount block must not use Terraform interpolation ('${' / '%{'); "
        "keep it plain bash so tests execute the shipped code verbatim"
    )
    # The block is extracted and executed here, so anything in it that writes
    # outside $DATA_MNT would write to the machine running the tests. The
    # fstab append and the recursive chown deliberately live outside the
    # markers; this keeps them there.
    assert "/etc/fstab" not in block, (
        "the /etc/fstab append must stay outside the data-disk-mount markers — "
        "the block is executed verbatim by these tests"
    )
    return block


def _run(
    tmp_path: Path,
    *,
    blkid: dict[str, str] | None = None,
    blkid_exit: int | None = None,
    already_mounted: bool = False,
    resize_exit: int = 0,
) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Execute the template's data-disk-mount block against a sandbox.

    ``blkid`` maps blkid tags (TYPE, PTTYPE, LABEL, ...) to the values the
    stub reports; an empty mapping is a disk nothing is recognised on.
    ``blkid_exit`` forces every blkid call to exit with that code instead,
    standing in for a probe that could not be run at all.

    Returns the finished process and the recorded stub invocations.
    """
    bash = shutil.which("bash")
    assert bash, "bash required"

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    calls.write_text("")

    tags_dir = tmp_path / "blkid_tags"
    tags_dir.mkdir()
    for tag, value in (blkid or {}).items():
        (tags_dir / tag).write_text(value)

    exits = {"resize2fs": resize_exit}
    for name in STUBS:
        stub = bin_dir / name
        stub.write_text(
            "#!/bin/bash\n"
            f'echo "{name} $*" >> "$CALLS"\n'
            # `mountpoint -q` decides whether the block mounts; drive it from
            # the fixture rather than from the sandbox's real mount table.
            + (f"exit {0 if already_mounted else 1}\n" if name == "mountpoint" else "")
            + f"exit {exits.get(name, 0)}\n"
        )
        stub.chmod(0o755)
    (bin_dir / "blkid").write_text(BLKID_STUB)
    (bin_dir / "blkid").chmod(0o755)

    data_dev = tmp_path / "google-data"
    data_dev.write_bytes(b"")
    data_mnt = tmp_path / "data"

    script = (
        "set -euo pipefail\n"
        f'export PATH="{bin_dir}:$PATH"\n'
        f'export CALLS="{calls}"\n'
        f'export BLKID_TAGS="{tags_dir}"\n'
        f'export BLKID_DEV="{data_dev}"\n'
        f'export BLKID_FORCE_EXIT="{"" if blkid_exit is None else blkid_exit}"\n'
        f'DATA_DEV="{data_dev}"\n'
        f'DATA_MNT="{data_mnt}"\n' + _block()
    )
    proc = subprocess.run([bash, "-c", script], capture_output=True, text=True)
    return proc, [line for line in calls.read_text().splitlines() if line]


def _names(calls: list[str]) -> list[str]:
    return [line.split(" ", 1)[0] for line in calls]


EXT4 = {"TYPE": "ext4"}


def test_every_boot_resizes_the_filesystem_onto_the_device(tmp_path):
    """The fix itself: an in-place disk grow reaches ext4 at the next boot."""
    proc, calls = _run(tmp_path, blkid=EXT4)
    assert proc.returncode == 0, f"block failed: {proc.stderr}"

    resize = [line for line in calls if line.startswith("resize2fs ")]
    assert len(resize) == 1, f"expected exactly one resize2fs call, got {resize}"
    # Exact argv, not a substring: a resize aimed at a neighbouring device
    # would grow the wrong filesystem and still contain the right prefix.
    assert resize[0] == f"resize2fs {tmp_path / 'google-data'}", (
        f"resize2fs must be given exactly the data device, got {resize[0]!r}"
    )


def test_the_disk_tools_all_address_the_data_device(tmp_path):
    """mkfs and mount must name the same device the probe and the resize do."""
    _, calls = _run(tmp_path, blkid={})
    dev = str(tmp_path / "google-data")
    mnt = str(tmp_path / "data")
    by_name = {line.split(" ", 1)[0]: line for line in calls}
    assert by_name["mkfs.ext4"] == f"mkfs.ext4 {dev}"
    assert by_name["mount"] == f"mount -o discard,defaults {dev} {mnt}"
    assert by_name["mountpoint"] == f"mountpoint -q {mnt}"
    assert by_name["resize2fs"] == f"resize2fs {dev}"


def test_the_resize_follows_the_mount(tmp_path):
    """An online resize reconciles a filesystem the block has already mounted.

    Running it earlier would resize a device this boot has not yet proven it
    can mount, and would lose the online path on a VM where /data is already
    mounted from fstab.
    """
    _, calls = _run(tmp_path, blkid=EXT4)
    names = _names(calls)
    assert "mount" in names and "resize2fs" in names
    assert names.index("mount") < names.index("resize2fs"), (
        f"resize2fs must run after the mount, got {names}"
    )


def test_an_already_mounted_data_dir_is_still_resized(tmp_path):
    """A VM whose fstab entry mounted /data before the script ran.

    The block skips its own `mount` there, and that must not skip the resize
    with it — this is the common case on every boot after the first.
    """
    _, calls = _run(tmp_path, blkid=EXT4, already_mounted=True)
    names = _names(calls)
    assert "mount" not in names, "an already-mounted /data must not be re-mounted"
    assert "resize2fs" in names, (
        "resize2fs must run even when the block did not do the mounting itself"
    )


def test_a_failing_resize_does_not_cost_the_instance_its_boot(tmp_path):
    """resize2fs is best-effort, deliberately.

    The script runs under `set -euo pipefail`, so a bare call would abort the
    whole boot — no containers, no Caddy, a dead instance — over a filesystem
    that is merely smaller than its device. That is the state every boot
    before this block shipped left the disk in, tolerated silently. The
    failure is logged loudly instead.
    """
    proc, calls = _run(tmp_path, blkid=EXT4, resize_exit=1)
    assert proc.returncode == 0, (
        "a failing resize2fs must not abort the startup script: "
        f"{proc.stdout}\n{proc.stderr}"
    )
    assert "resize2fs" in _names(calls)
    assert "ERROR" in proc.stdout, (
        f"a failed resize must be logged loudly, got: {proc.stdout!r}"
    )


def test_a_fresh_disk_is_formatted_and_then_resized(tmp_path):
    """blkid recognises nothing on a never-used disk: format, mount, resize."""
    proc, calls = _run(tmp_path, blkid={})
    assert proc.returncode == 0, f"block failed: {proc.stderr}"
    names = _names(calls)
    assert "mkfs.ext4" in names, "a disk with no filesystem must be formatted"
    assert names.index("mkfs.ext4") < names.index("mount")
    assert "resize2fs" in names


def test_an_existing_filesystem_is_never_reformatted(tmp_path):
    """The data disk carries the instance's whole state — mkfs would erase it."""
    _, calls = _run(tmp_path, blkid=EXT4)
    assert "mkfs.ext4" not in _names(calls), (
        "a disk already carrying ext4 must never be reformatted"
    )


def test_the_format_decision_asks_blkid_for_an_exact_filesystem_type(tmp_path):
    """One tag, one value — not a grep over everything blkid prints.

    `blkid DEV | grep -q ext4` matched the string anywhere in the output, so a
    LABEL or a UUID that happened to contain it read as an ext4 filesystem.
    """
    _, calls = _run(tmp_path, blkid=EXT4)
    dev = str(tmp_path / "google-data")
    probes = [line for line in calls if line.startswith("blkid ")]
    assert f"blkid -o value -s TYPE {dev}" in probes, (
        f"the filesystem type must be read as a single exact value, got {probes}"
    )
    # A disk whose ext4 sits inside a partition reports no TYPE at all on the
    # raw device — only PTTYPE — so TYPE alone cannot tell it from a blank one.
    assert f"blkid -o value -s PTTYPE {dev}" in probes, (
        f"a partition table must be probed for in its own right, got {probes}"
    )


@pytest.mark.parametrize("fstype", ["xfs", "crypto_LUKS", "btrfs", "ext2"])
def test_a_foreign_filesystem_aborts_the_boot_instead_of_being_overwritten(
    tmp_path, fstype
):
    """Anything that is not exactly ext4 is somebody's data until proven otherwise.

    The old probe read every non-match as a fresh disk and ran `mkfs.ext4 -F`
    over it, on every boot. A data disk restored from a snapshot of another
    origin is the realistic way to get here.
    """
    proc, calls = _run(tmp_path, blkid={"TYPE": fstype})
    assert proc.returncode != 0, (
        f"a {fstype} data disk must abort the boot, not be reformatted: {proc.stdout}"
    )
    assert "mkfs.ext4" not in _names(calls), f"a {fstype} data disk must never be formatted"
    assert "mount" not in _names(calls), "an unrecognised data disk must not be mounted"
    assert fstype in proc.stderr and "ERROR" in proc.stderr, (
        f"the refusal must name what it found, got: {proc.stderr!r}"
    )


@pytest.mark.parametrize("pttype", ["gpt", "dos"])
def test_a_partitioned_disk_aborts_the_boot(tmp_path, pttype):
    """An ext4 inside a partition leaves the raw device with no TYPE at all.

    blkid reports only the partition table there, which the old probe read as
    an empty disk — and `mkfs.ext4 -F` on the raw device takes the partition
    table and every partition with it.
    """
    proc, calls = _run(tmp_path, blkid={"PTTYPE": pttype})
    assert proc.returncode != 0, (
        f"a partitioned data disk must abort the boot: {proc.stdout}"
    )
    assert "mkfs.ext4" not in _names(calls), (
        "a disk carrying a partition table must never be formatted whole"
    )
    assert pttype in proc.stderr and "ERROR" in proc.stderr, (
        f"the refusal must name what it found, got: {proc.stderr!r}"
    )


def test_a_label_that_merely_contains_ext4_is_not_an_ext4_filesystem(tmp_path):
    """The decision reads TYPE, so a matching string elsewhere changes nothing.

    Under the old substring probe this disk skipped the mkfs and went straight
    to a mount that could not work; the type is what has to answer.
    """
    proc, calls = _run(tmp_path, blkid={"TYPE": "xfs", "LABEL": "ext4-backup"})
    assert proc.returncode != 0, (
        f"a LABEL containing 'ext4' must not pass for an ext4 filesystem: {proc.stdout}"
    )
    assert "mkfs.ext4" not in _names(calls)
    assert "xfs" in proc.stderr


def test_an_unreadable_probe_is_never_read_as_an_empty_disk(tmp_path):
    """blkid exits 2 for "nothing here" — any other failure is not an answer.

    Tolerating every non-zero exit would put a blkid that could not run at all
    on the same footing as a blank disk, which is precisely the mkfs branch.
    """
    proc, calls = _run(tmp_path, blkid_exit=4)
    assert proc.returncode != 0, (
        f"a failed probe must abort the boot, not format the disk: {proc.stdout}"
    )
    assert "mkfs.ext4" not in _names(calls), (
        "a disk whose contents could not be probed must never be formatted"
    )
    assert "ERROR" in proc.stderr, f"the failed probe must be logged: {proc.stderr!r}"


def test_the_fresh_disk_format_is_not_forced():
    """No `-F`: the probe is what decides, and it is the only thing that does.

    `-F` silences mke2fs's plausibility warnings about a device that looks
    occupied — precisely the doubt the probe has just resolved. It buys
    nothing here (a non-interactive mke2fs walks past those warnings anyway),
    and dropping it keeps the whole decision in one reviewable place instead
    of leaving a forced mkfs behind a probe that could later be loosened.
    """
    assert "mkfs.ext4 -F" not in _block(), (
        "mkfs.ext4 must not be forced: the blkid probe above is what decides "
        "whether this disk may be formatted"
    )


def test_the_block_and_the_fstab_line_stay_inside_the_device_guard():
    """The extracted block is the body of `if [ -b "$DATA_DEV" ]`.

    The guard itself lives outside the markers so the tests can drive the
    block with a regular file, and the fstab append lives after them so the
    tests do not execute it — but both must stay within the guard, or a VM
    with no data disk attached would mount and fstab-pin a device that is not
    there. `guard < begin` alone would not catch the block drifting past the
    closing `fi`, so the whole region is checked.
    """
    lines = TPL.read_text().splitlines()
    guard = next(i for i, ln in enumerate(lines) if ln == 'if [ -b "$DATA_DEV" ]; then')
    begin = next(i for i, ln in enumerate(lines) if ln.startswith(BEGIN))
    end = next(i for i, ln in enumerate(lines) if ln.startswith(END))
    fstab = next(i for i, ln in enumerate(lines) if "/etc/fstab" in ln)
    # The guard is at column 0, so its `fi` is the next line that is exactly
    # "fi" — everything nested inside it is indented.
    closing = next(i for i, ln in enumerate(lines[guard + 1 :], guard + 1) if ln == "fi")

    assert guard < begin < end < fstab < closing, (
        "expected order: `if [ -b $DATA_DEV ]` < marked block < /etc/fstab "
        f"append < closing `fi`, got {guard=} {begin=} {end=} {fstab=} {closing=}"
    )
