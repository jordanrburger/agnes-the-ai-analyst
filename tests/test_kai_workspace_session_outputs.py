"""The engine workspace tarball carries the host session dir's ``outputs/``.

A conversation that ran on the docker provider wrote its deliverables into
``<DATA_DIR>/users/<email>/sessions/<chat>/outputs`` (the bind-mounted
``/work/outputs``). When the instance switches to the kai-agent engine the
same conversation continues there — and the engine rebuilds its sandbox
from this tarball, so those files must ride along or the agent would be
asked about a report it can no longer see.
"""

from __future__ import annotations

import io
import tarfile

from app.chat.workdir import session_dir_for
from tests.test_kai_workspace_profile import _session


def _members(archive: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}


def test_the_engine_workspace_carries_the_host_session_outputs(seeded_app, monkeypatch, tmp_path):
    import app.api.kai as kai_mod

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = _session()
    outputs = session_dir_for(session.user_email, session.id) / "outputs"
    outputs.mkdir(parents=True)
    (outputs / "report.csv").write_bytes(b"region,total\nA,350\n")
    (outputs / "charts").mkdir()
    (outputs / "charts" / "a.png").write_bytes(b"\x89PNG")
    (outputs / ".hidden").write_bytes(b"skip me")

    members = _members(kai_mod._build_workspace_archive(session))

    assert members["outputs/report.csv"] == b"region,total\nA,350\n"
    assert members["outputs/charts/a.png"] == b"\x89PNG"
    assert "outputs/.hidden" not in members


def test_a_conversation_without_host_outputs_packs_nothing_extra(seeded_app, monkeypatch, tmp_path):
    import app.api.kai as kai_mod

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    members = _members(kai_mod._build_workspace_archive(_session()))
    assert not any(name.startswith("outputs/") for name in members)


def test_a_symlinked_outputs_dir_is_never_followed_into_the_host(seeded_app, monkeypatch, tmp_path):
    import app.api.kai as kai_mod

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = _session()
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "host.txt").write_bytes(b"host file")
    sdir = session_dir_for(session.user_email, session.id)
    sdir.mkdir(parents=True)
    (sdir / "outputs").symlink_to(secret, target_is_directory=True)

    members = _members(kai_mod._build_workspace_archive(session))
    assert not any(name.startswith("outputs/") for name in members)


def test_the_outputs_walk_is_capped(seeded_app, monkeypatch, tmp_path):
    import app.api.kai as kai_mod

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(kai_mod, "_SESSION_OUTPUTS_MAX_FILES", 5)
    session = _session()
    outputs = session_dir_for(session.user_email, session.id) / "outputs"
    outputs.mkdir(parents=True)
    for i in range(12):
        (outputs / f"f{i:02d}.txt").write_bytes(b"x")

    members = _members(kai_mod._build_workspace_archive(session))
    assert 0 < sum(1 for name in members if name.startswith("outputs/")) <= 5
