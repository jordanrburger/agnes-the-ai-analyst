from types import SimpleNamespace

import pytest

from app.artifacts import system_refs


@pytest.fixture
def no_viewer(monkeypatch):
    monkeypatch.setattr(system_refs, "content_system_viewer", lambda user: "u1")


def test_content_system_without_ref_is_none():
    assert system_refs.content_system_link(None, {"id": "u1"}) is None


def test_content_system_resolves_to_title_and_link(monkeypatch, no_viewer):
    from src.content_systems import resolve

    monkeypatch.setattr(
        resolve, "resolve", lambda ref, viewer: SimpleNamespace(ref="board-voice@2", title="Board voice")
    )
    assert system_refs.content_system_link("board-voice", {"id": "u1"}) == (
        "Board voice v2",
        "/artifacts/content-systems/board-voice@2",
    )


def test_unresolvable_content_system_shows_the_ref(monkeypatch, no_viewer):
    from src.content_systems import resolve

    def fail(ref, viewer):
        raise resolve.ContentSystemError("gone")

    monkeypatch.setattr(resolve, "resolve", fail)
    assert system_refs.content_system_link("board-voice@9", {"id": "u1"}) == ("board-voice@9", None)


class _Repo:
    def __init__(self, row, version=True):
        self.row, self.version = row, version

    def get(self, ds_id):
        return self.row

    def get_version(self, ds_id, number):
        return {"number": number} if self.version else None


@pytest.mark.parametrize(
    ("ref", "state", "repo", "expected"),
    [
        (None, None, _Repo(None), None),
        ("ds1@2", "unresolved", _Repo({"id": "ds1"}), ("ds1@2", None)),
        ("ds1@latest", None, _Repo({"id": "ds1"}), ("ds1@latest", None)),
        ("ds1@2", None, _Repo(None), ("ds1@2", None)),
        ("ds1@2", None, _Repo({"id": "ds1"}, version=False), ("ds1@2", None)),
        (
            "ds1@2",
            None,
            _Repo({"id": "ds1", "slug": "brand", "name": "Brand"}),
            ("Brand v2", "/artifacts?view=systems&sel=design%3Abrand"),
        ),
        ("ds1@3", None, _Repo({"id": "ds1"}), ("ds1 v3", "/artifacts?view=systems&sel=design%3Ads1")),
    ],
)
def test_design_system_link(monkeypatch, ref, state, repo, expected):
    import src.repositories as repositories

    monkeypatch.setattr(repositories, "design_systems_repo", lambda: repo)
    assert system_refs.design_system_link(ref, state) == expected
