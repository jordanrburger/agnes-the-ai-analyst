"""Persistent data-disk preparation in the customer-instance startup script.

The block decides the fate of the disk holding an instance's entire state, and
it runs on every boot. Two contracts are pinned here.

**What is already on the disk decides whether it gets formatted, and that
decision fails closed.** One low-level ``blkid -p`` probe answers it: exactly
``ext4`` and nothing else is mounted as-is, a device blkid recognises nothing
at all on (exit 2) is formatted, and everything else stops the boot — a
foreign filesystem, a partition table, an ext4 that also carries one,
colliding signatures (exit 8, which cached blkid reports as a bare exit 2),
or a probe that could not run. A substring match over blkid's whole output
would read a mere ``LABEL`` as a filesystem and every non-match as a fresh
disk.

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
exercise the real shell code rather than a re-implementation of it. The blkid
fixtures below are the values measured from util-linux 2.38.1 against real
devices, one case per branch.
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
# `mkdir` and `grep` are left real: both stay inside the sandbox.
STUBS = ("blkid", "dd", "mkfs.ext4", "mount", "mountpoint", "resize2fs")

# What `blkid -p -o value -s TYPE -s PTTYPE DEV` prints and exits, measured
# against real devices under util-linux 2.38.1. Every branch of the block is
# one of these.
BARE_EXT4 = ("ext4", 0)  # what this script's own mkfs leaves behind
BLANK = ("", 2)  # nothing recognised at all — the only formattable state
GPT_ONLY = ("gpt", 0)  # an ext4 living inside a partition, not on the device
XFS = ("xfs", 0)
LUKS = ("crypto_LUKS", 0)
EXT4_PLUS_PTABLE = ("ext4\ndos", 0)  # a filesystem *and* a partition table
AMBIVALENT = ("", 8)  # colliding signatures; cached blkid calls this exit 2
NO_BLKID = ("", 127)  # blkid not installed
UNREADABLE = ("", 2)  # every read fails: blkid(8) answers this exactly like BLANK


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
    disk: tuple[str, int] = BARE_EXT4,
    *,
    already_mounted: bool = False,
    resize_exit: int = 0,
    dd_exit: int = 0,
) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Execute the template's data-disk-mount block against a sandbox.

    ``disk`` is what the blkid probe reports: (printed tags, exit code).
    ``dd_exit`` is whether the device can be read at all.

    Returns the finished process and the recorded stub invocations.
    """
    bash = shutil.which("bash")
    assert bash, "bash required"

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    calls.write_text("")

    blkid_out, blkid_exit = disk
    exits = {"resize2fs": resize_exit, "blkid": blkid_exit, "dd": dd_exit}
    for name in STUBS:
        stub = bin_dir / name
        stub.write_text(
            "#!/bin/bash\n"
            f'echo "{name} $*" >> "$CALLS"\n'
            + (f'printf "%s" "$BLKID_OUT"\n' if name == "blkid" else "")
            # `mountpoint -q` decides whether the block mounts; drive it from
            # the fixture rather than from the sandbox's real mount table.
            + (f"exit {0 if already_mounted else 1}\n" if name == "mountpoint" else "")
            + f"exit {exits.get(name, 0)}\n"
        )
        stub.chmod(0o755)

    data_dev = tmp_path / "google-data"
    data_dev.write_bytes(b"")
    data_mnt = tmp_path / "data"

    script = (
        "set -euo pipefail\n"
        f'export PATH="{bin_dir}:$PATH"\n'
        f'export CALLS="{calls}"\n'
        f"export BLKID_OUT={blkid_out!r}\n"
        f'DATA_DEV="{data_dev}"\n'
        f'DATA_MNT="{data_mnt}"\n' + _block()
    )
    proc = subprocess.run([bash, "-c", script], capture_output=True, text=True)
    return proc, [line for line in calls.read_text().splitlines() if line]


def _names(calls: list[str]) -> list[str]:
    return [line.split(" ", 1)[0] for line in calls]


def test_every_boot_resizes_the_filesystem_onto_the_device(tmp_path):
    """The fix itself: an in-place disk grow reaches ext4 at the next boot."""
    proc, calls = _run(tmp_path)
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
    _, calls = _run(tmp_path, BLANK)
    dev = str(tmp_path / "google-data")
    mnt = str(tmp_path / "data")
    by_name = {line.split(" ", 1)[0]: line for line in calls}
    assert by_name["dd"] == f"dd if={dev} of=/dev/null bs=1M count=1 status=none"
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
    _, calls = _run(tmp_path)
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
    _, calls = _run(tmp_path, already_mounted=True)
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
    proc, calls = _run(tmp_path, resize_exit=1)
    assert proc.returncode == 0, (
        "a failing resize2fs must not abort the startup script: "
        f"{proc.stdout}\n{proc.stderr}"
    )
    assert "resize2fs" in _names(calls)
    assert "ERROR" in proc.stdout, (
        f"a failed resize must be logged loudly, got: {proc.stdout!r}"
    )


def test_a_disk_nothing_is_recognised_on_is_formatted_and_then_resized(tmp_path):
    """Exit 2 is the one state that may be formatted: a never-used disk."""
    proc, calls = _run(tmp_path, BLANK)
    assert proc.returncode == 0, f"block failed: {proc.stderr}"
    names = _names(calls)
    assert "mkfs.ext4" in names, "a disk with no filesystem must be formatted"
    assert names.index("mkfs.ext4") < names.index("mount")
    assert "resize2fs" in names


def test_an_existing_filesystem_is_never_reformatted(tmp_path):
    """The data disk carries the instance's whole state — mkfs would erase it."""
    _, calls = _run(tmp_path)
    assert "mkfs.ext4" not in _names(calls), (
        "a disk already carrying ext4 must never be reformatted"
    )


def test_the_decision_rests_on_one_low_level_probe_of_exact_tag_values(tmp_path):
    """`blkid -p`, by value, both tags, one call.

    `blkid DEV | grep -q ext4` matched the string anywhere in the output, so a
    LABEL or UUID containing it read as an ext4 filesystem. `-p` matters on
    top of that: plain blkid answers from a cache that can be stale, and
    reports a disk with colliding signatures as a bare exit 2 — the same
    answer it gives for a blank one, which is the branch that formats.
    """
    _, calls = _run(tmp_path)
    dev = str(tmp_path / "google-data")
    probes = [line for line in calls if line.startswith("blkid ")]
    assert probes == [f"blkid -p -o value -s TYPE -s PTTYPE {dev}"], (
        f"expected exactly one low-level probe by tag value, got {probes}"
    )


@pytest.mark.parametrize(
    "disk,what",
    [
        (XFS, "a foreign filesystem"),
        (LUKS, "a LUKS container"),
        (GPT_ONLY, "a partition table, the ext4 living inside a partition"),
        (EXT4_PLUS_PTABLE, "an ext4 that also carries a partition table"),
        (AMBIVALENT, "colliding signatures blkid refuses to disambiguate"),
        (NO_BLKID, "a probe that could not run at all"),
        (("ext4-backup", 0), "a value that merely contains 'ext4'"),
    ],
)
def test_anything_but_a_bare_ext4_stops_the_boot(tmp_path, disk, what):
    """Everything that is not exactly `ext4` is somebody's data until proven otherwise.

    The old probe read most of these as a fresh disk and ran `mkfs.ext4 -F`
    over them, on every boot. A data disk restored from a snapshot of another
    origin is the realistic way to get here.
    """
    proc, calls = _run(tmp_path, disk)
    assert proc.returncode != 0, f"{what} must stop the boot: {proc.stdout}"
    assert "mkfs.ext4" not in _names(calls), f"{what} must never be formatted"
    assert "mount" not in _names(calls), f"{what} must not be mounted"
    assert "ERROR" in proc.stderr, f"the refusal must be logged, got: {proc.stderr!r}"


def test_a_disk_that_cannot_be_read_is_never_mistaken_for_a_blank_one(tmp_path):
    """blkid(8): exit 2 also means "impossible to gather any information".

    Measured on a dm-error device whose every read returns EIO, `blkid -p`
    prints nothing, writes nothing to stderr and exits 2 — byte-identical to
    a never-used disk, which is the one state that may be formatted. A disk
    throwing I/O errors would therefore have been erased. Reading a megabyte
    of it is the independent proof that it really is blank.
    """
    proc, calls = _run(tmp_path, UNREADABLE, dd_exit=1)
    assert proc.returncode != 0, (
        f"an unreadable device must stop the boot: {proc.stdout}\n{proc.stderr}"
    )
    assert "mkfs.ext4" not in _names(calls), (
        "a device that could not be read must never be formatted"
    )
    assert "mount" not in _names(calls)
    assert "ERROR" in proc.stderr, f"the refusal must be logged: {proc.stderr!r}"


def test_the_readability_check_runs_only_on_the_format_path(tmp_path):
    """An existing ext4 is mounted without the block reading the device itself.

    The check exists to qualify the mkfs, and every boot after the first takes
    the other branch — there is nothing to prove there.
    """
    _, calls = _run(tmp_path)
    assert "dd" not in _names(calls), (
        f"a disk already carrying ext4 needs no read check, got {_names(calls)}"
    )


def test_the_refusal_says_what_it_found(tmp_path):
    """A boot that stops has to leave the operator something to act on."""
    proc, _ = _run(tmp_path, XFS)
    assert "xfs" in proc.stderr and str(tmp_path / "google-data") in proc.stderr, (
        f"the refusal must name the device and the tags, got: {proc.stderr!r}"
    )


def test_the_format_is_not_forced():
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
