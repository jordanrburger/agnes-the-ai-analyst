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
from dataclasses import dataclass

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


async def stage_agnes_wheel(stage, *, artifact: AgnesWheelArtifact | None = None) -> str | None:
    selected = await asyncio.to_thread(select_agnes_wheel) if artifact is None else artifact
    if selected.filename is None:
        await stage(SANDBOX_WHEEL_READY, b"")
        return None
    dest = f"{SANDBOX_WHEEL_DIR}/{selected.filename}"
    await stage(dest, selected.data)
    await stage(SANDBOX_WHEEL_READY, b"")
    logger.info("staged agnes wheel %s (%d bytes) at %s", selected.filename, len(selected.data), dest)
    return dest
