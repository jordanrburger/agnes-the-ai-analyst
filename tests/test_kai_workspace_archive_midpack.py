from __future__ import annotations

import io
import tarfile

import pytest
from fastapi import HTTPException

from tests.test_kai_workspace_profile import _session

TEMPLATE_FILE = "NOTES.md"


@pytest.fixture
def churning_skill(seeded_app, monkeypatch):
    import app.api.kai as kai_mod
    from app.api.initial_workspace import _write_section
    from app.utils import get_initial_workspace_dir

    template = get_initial_workspace_dir() / "workspace"
    template.mkdir(parents=True, exist_ok=True)
    skill = template / TEMPLATE_FILE
    skill.write_bytes(b"x" * 5000)
    _write_section({"url": "https://example.com/template.git"})

    original = tarfile.TarFile.gettarinfo
    state = {"shrinks_left": 0}

    def gettarinfo_then_shrink(self, name=None, arcname=None, fileobj=None):
        if name != str(skill) or state["shrinks_left"] <= 0:
            return original(self, name, arcname, fileobj)
        state["shrinks_left"] -= 1
        skill.write_bytes(b"x" * 5000)
        info = original(self, name, arcname, fileobj)
        skill.write_bytes(b"y")
        return info

    monkeypatch.setattr(tarfile.TarFile, "gettarinfo", gettarinfo_then_shrink)
    return kai_mod, state


def _read_back(archive: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}


def test_a_stable_tree_packs_on_the_first_attempt(churning_skill):
    kai_mod, _state = churning_skill

    archive = kai_mod._build_workspace_archive(_session())

    assert _read_back(archive)[TEMPLATE_FILE] == b"x" * 5000


def test_a_file_shrinking_during_the_pack_fails_the_pack_rather_than_corrupting_it(churning_skill):
    kai_mod, state = churning_skill
    state["shrinks_left"] = 1

    with pytest.raises(OSError, match="unexpected end of data"):
        kai_mod._build_workspace_archive_once(_session())


def test_one_file_shrinking_during_the_pack_is_absorbed_by_the_rebuild(churning_skill):
    kai_mod, state = churning_skill
    state["shrinks_left"] = 1

    archive = kai_mod._build_workspace_archive(_session())

    assert _read_back(archive)[TEMPLATE_FILE] == b"y"
    assert state["shrinks_left"] == 0


def test_a_file_that_keeps_shrinking_answers_a_typed_500(churning_skill):
    kai_mod, state = churning_skill
    state["shrinks_left"] = 2

    with pytest.raises(HTTPException) as exc:
        kai_mod._build_workspace_archive(_session())

    assert exc.value.status_code == 500
    assert exc.value.detail == "kai_workspace_invalid"
