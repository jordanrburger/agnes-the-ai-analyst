"""Provider-agnostic sandbox file staging.

Boot-time files every provider stages into the sandbox through the
provider-supplied ``stage`` callable (``SandboxProvider.stage_file``):
the restored-conversation transcript and the agnes CLI wheel. Providers
that own their workspace delivery (``syncs_workspace = True``) still use
this layer — staging is not workspace sync.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

logger = logging.getLogger(__name__)


# Restored-conversation transcript for a FRESH sandbox of a chat that already
# has history (crash respawn, post-restart resume-legacy, cross-gateway
# takeover). The manager builds it from persisted chat_messages and stages
# it before spawn completes; the runner appends it to the agent's system
# prompt at boot. Outside /work so it never lands in the user's workspace
# tree. Replaces the old replay-3-raw-user-turns-over-stdin approach, which
# dropped all assistant/tool context AND burned one LLM turn per replayed
# message.
SANDBOX_CONTEXT_RESTORE = "/tmp/agnes-context.md"

SANDBOX_CONTEXT_HISTORY = "/tmp/agnes-history.md"

# Directory the runner pip-installs the agnes CLI wheel from at boot
# (app/chat/runner.py::_install_agnes_cli). Deliberately OUTSIDE the
# workspace (/work): the workspace is the user's bind-mounted / engine-owned
# tree, so staging a ~4 MB wheel there would pollute it on every spawn.
# /tmp is ephemeral sandbox state.
SANDBOX_WHEEL_DIR = "/tmp/agnes-cli"

# Sentinel the runner waits on before installing. The runner process starts
# (inside provider.spawn) BEFORE this staging runs, so without a barrier the
# runner would glob an empty staging dir and skip the install (the race that
# left `agnes` absent). Written right after the wheel — it guarantees the
# wheel ONLY.
SANDBOX_WHEEL_READY = f"{SANDBOX_WHEEL_DIR}/.ready"


@dataclass(frozen=True)
class AgnesWheelArtifact:
    filename: str | None
    data: bytes
    sha256: str | None


@dataclass(frozen=True)
class AgnesWheelMount:
    source: Path
    filename: str
    sha256: str


def _validate_wheel_identity(filename: str | None, sha256: str | None) -> None:
    if (
        not isinstance(filename, str)
        or re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,250}\.whl", filename) is None
        or ".." in filename
        or not isinstance(sha256, str)
        or re.fullmatch(r"[a-f0-9]{64}", sha256) is None
    ):
        raise ValueError("Invalid captured CLI wheel identity")


def _wheel_cache_parent(sha256: str, *, create: bool) -> tuple[int, Path]:
    from app.utils import get_data_dir

    root = get_data_dir().resolve()
    if create:
        root.mkdir(parents=True, exist_ok=True)
    parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        information = os.fstat(parent)
        if information.st_uid not in (0, os.geteuid()) or information.st_mode & 0o022:
            raise ValueError("CLI wheel data directory must not be writable by other users")
        for name in ("native_runtime", "cli_wheels", sha256):
            if create:
                try:
                    os.mkdir(name, 0o700, dir_fd=parent)
                except FileExistsError:
                    pass
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            try:
                information = os.fstat(child)
                if information.st_uid != os.geteuid() or information.st_mode & 0o077:
                    raise ValueError("CLI wheel cache must be private to the server")
            except BaseException:
                os.close(child)
                raise
            os.close(parent)
            parent = child
        return parent, root / "native_runtime" / "cli_wheels" / sha256
    except BaseException:
        os.close(parent)
        raise


def _verify_cached_wheel(parent: int, mount: AgnesWheelMount) -> None:
    fd = os.open(mount.filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        information = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(information.st_mode)
            or stat.S_IMODE(information.st_mode) != 0o444
            or information.st_uid != os.geteuid()
            or information.st_nlink != 1
            or not 0 < information.st_size <= 128 * 1024 * 1024
        ):
            raise ValueError("CLI wheel cache requires a bounded immutable regular file")
        if hashlib.file_digest(stream, "sha256").hexdigest() != mount.sha256:
            raise ValueError("Cached CLI wheel does not match the captured artifact")


def validate_agnes_wheel_mount(mount: AgnesWheelMount) -> None:
    _validate_wheel_identity(mount.filename, mount.sha256)
    parent, directory = _wheel_cache_parent(mount.sha256, create=False)
    try:
        if mount.source != directory / mount.filename:
            raise ValueError("CLI wheel mount must use the server cache")
        _verify_cached_wheel(parent, mount)
    finally:
        os.close(parent)


def cache_agnes_wheel(artifact: AgnesWheelArtifact) -> AgnesWheelMount:
    _validate_wheel_identity(artifact.filename, artifact.sha256)
    if (
        not isinstance(artifact.filename, str)
        or not isinstance(artifact.sha256, str)
        or not 0 < len(artifact.data) <= 128 * 1024 * 1024
        or hashlib.sha256(artifact.data).hexdigest() != artifact.sha256
    ):
        raise ValueError("Invalid captured CLI wheel bytes")
    parent, directory = _wheel_cache_parent(artifact.sha256, create=True)
    temporary = "." + uuid4().hex
    mount = AgnesWheelMount(directory / artifact.filename, artifact.filename, artifact.sha256)
    try:
        try:
            _verify_cached_wheel(parent, mount)
        except FileNotFoundError:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            with os.fdopen(fd, "wb") as stream:
                stream.write(artifact.data)
                stream.flush()
                os.fchmod(stream.fileno(), 0o444)
                os.fsync(stream.fileno())
            os.replace(temporary, mount.filename, src_dir_fd=parent, dst_dir_fd=parent)
            _verify_cached_wheel(parent, mount)
        return mount
    finally:
        try:
            os.unlink(temporary, dir_fd=parent)
        except FileNotFoundError:
            pass
        os.close(parent)


def select_agnes_wheel() -> AgnesWheelArtifact:
    from app.api.cli_artifacts import _find_wheel

    wheel = _find_wheel()
    if wheel is None:
        logger.warning(
            "stage_agnes_wheel: no wheel found under %s — the `agnes` CLI "
            "will be absent in the sandbox (dev image without `uv build`?)",
            os.environ.get("AGNES_CLI_DIST_DIR", "/app/dist"),
        )
        return AgnesWheelArtifact(None, b"", None)
    data = wheel.read_bytes()
    return AgnesWheelArtifact(wheel.name, data, hashlib.sha256(data).hexdigest())


async def stage_agnes_wheel(
    stage, *, artifact: AgnesWheelArtifact | None = None, mounted: AgnesWheelMount | None = None
) -> str | None:
    selected = await asyncio.to_thread(select_agnes_wheel) if artifact is None else artifact
    if selected.filename is None:
        await stage(SANDBOX_WHEEL_READY, b"")
        return None
    dest = f"{SANDBOX_WHEEL_DIR}/{selected.filename}"
    uses_mount = (
        isinstance(mounted, AgnesWheelMount)
        and mounted.filename == selected.filename
        and mounted.sha256 == selected.sha256
    )
    if not uses_mount:
        await stage(dest, selected.data)
    await stage(SANDBOX_WHEEL_READY, b"")
    logger.info(
        "%s agnes wheel %s (%d bytes) at %s",
        "mounted" if uses_mount else "staged",
        selected.filename,
        len(selected.data),
        dest,
    )
    return dest
