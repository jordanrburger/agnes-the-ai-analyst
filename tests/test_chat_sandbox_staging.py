"""Provider-agnostic sandbox staging (app/chat/sandbox_staging.py).

``stage_agnes_wheel`` receives the provider-supplied ``async (path, data)``
callable, so a plain recorder is all these tests need — no fake sandbox.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
from pathlib import Path

import pytest

from app.chat.sandbox_staging import (
    SANDBOX_WHEEL_DIR,
    SANDBOX_WHEEL_READY,
    select_agnes_wheel,
    stage_agnes_wheel,
)


def _recorder():
    written: dict[str, bytes] = {}

    async def stage(path: str, data: bytes) -> None:
        written[path] = data

    return stage, written


@pytest.mark.parametrize("delivery", ["upload", "mounted", "different_mount"])
def test_stage_agnes_wheel_preserves_pep427_filename(tmp_path: Path, monkeypatch, delivery):
    """The wheel is staged under its original PEP 427 name (pip rejects a
    renamed wheel) in the dedicated dir outside /work."""

    async def _run():
        from app.chat.sandbox_staging import AgnesWheelArtifact, cache_agnes_wheel

        monkeypatch.setattr("app.utils.get_data_dir", lambda: tmp_path / "data")
        wheel = tmp_path / "agnes_the_ai_analyst-0.55.25-py3-none-any.whl"
        wheel.write_bytes(b"PK\x03\x04 fake wheel bytes")

        # Stub the shared wheel-discovery helper to return our fake wheel.
        monkeypatch.setattr("app.api.cli_artifacts._find_wheel", lambda: wheel)

        artifact = select_agnes_wheel()
        assert artifact.sha256 == hashlib.sha256(wheel.read_bytes()).hexdigest()
        wheel.write_bytes(b"different bytes with the same filename")
        mounted = None
        if delivery != "upload":
            candidate = artifact
            if delivery == "different_mount":
                candidate = AgnesWheelArtifact(
                    wheel.name, b"older artifact", hashlib.sha256(b"older artifact").hexdigest()
                )
            mounted = cache_agnes_wheel(candidate)
            assert mounted.source.read_bytes() == candidate.data
            assert stat.S_IMODE(mounted.source.stat().st_mode) == 0o444
            assert cache_agnes_wheel(candidate) == mounted
        stage, written = _recorder()
        dest = await stage_agnes_wheel(stage, artifact=artifact, mounted=mounted)

        expected = f"{SANDBOX_WHEEL_DIR}/{wheel.name}"
        assert dest == expected
        # Staged outside the workspace dir, and never flattened to a
        # version-less name pip would reject.
        assert not dest.startswith("/work")
        assert dest.endswith(".whl") and "0.55.25" in dest
        if delivery == "mounted":
            assert list(written) == [SANDBOX_WHEEL_READY]
        else:
            assert written[expected] == b"PK\x03\x04 fake wheel bytes"
        # Sentinel written so the runner's wait terminates.
        assert SANDBOX_WHEEL_READY in written

    asyncio.run(_run())


@pytest.mark.parametrize(
    "poison", ["symlink", "hardlink", "writable", "wrong_bytes", "unsafe_name", "directory_symlink"]
)
def test_cached_agnes_wheel_refuses_unsafe_or_changed_files(tmp_path: Path, monkeypatch, poison):
    from app.chat.sandbox_staging import AgnesWheelArtifact, cache_agnes_wheel

    monkeypatch.setattr("app.utils.get_data_dir", lambda: tmp_path / "data")
    data = b"original artifact"
    artifact = AgnesWheelArtifact("agnes-1.0-py3-none-any.whl", data, hashlib.sha256(data).hexdigest())
    mounted = cache_agnes_wheel(artifact)
    if poison == "symlink":
        outside = tmp_path / "outside.whl"
        outside.write_bytes(data)
        mounted.source.unlink()
        mounted.source.symlink_to(outside)
    elif poison == "hardlink":
        os.link(mounted.source, tmp_path / "alias.whl")
    elif poison == "writable":
        mounted.source.chmod(0o644)
    elif poison == "wrong_bytes":
        mounted.source.chmod(0o644)
        mounted.source.write_bytes(b"altered artifact")
        mounted.source.chmod(0o444)
    elif poison == "unsafe_name":
        artifact = AgnesWheelArtifact("../agnes-1.0-py3-none-any.whl", data, artifact.sha256)
    else:
        directory = mounted.source.parent
        outside = tmp_path / "outside"
        directory.rename(outside)
        directory.symlink_to(outside, target_is_directory=True)
    with pytest.raises((OSError, ValueError)):
        cache_agnes_wheel(artifact)


def test_stage_agnes_wheel_noop_when_no_wheel(monkeypatch):
    """A dev image without a built wheel returns None — but still writes the
    sentinel so the runner doesn't block on its bounded wait."""

    async def _run():
        monkeypatch.setattr("app.api.cli_artifacts._find_wheel", lambda: None)
        stage, written = _recorder()
        dest = await stage_agnes_wheel(stage)
        assert dest is None
        assert list(written) == [SANDBOX_WHEEL_READY]

    asyncio.run(_run())
