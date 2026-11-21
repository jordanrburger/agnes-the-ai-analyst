from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

import app.api.kai as kai_mod
from app.chat.data_overview import OverviewInputs, OverviewTable

STARTED = datetime(2026, 9, 30, 8, 0, tzinfo=UTC)
ARCNAME = ".claude/rules/agnes_data.md"


def _session(**kw):
    base = {
        "id": "s1",
        "user_email": "analyst@example.com",
        "is_co_session": False,
        "agent_id": None,
        "started_at": STARTED,
    }
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture
def overview_on(monkeypatch):
    seen = SimpleNamespace(as_of=None, user=None)

    def gather(user, conn, *, as_of):
        seen.as_of, seen.user = as_of, user
        return OverviewInputs(
            user_email=user["email"],
            as_of=as_of,
            ranking="user",
            detailed=(OverviewTable("orders", "materialized", "duckdb", "Orders."),),
        )

    monkeypatch.setattr(kai_mod, "_data_overview_enabled", lambda: True)
    monkeypatch.setattr(kai_mod, "_overview_user", lambda email, conn: {"id": "u1", "email": email})
    monkeypatch.setattr(kai_mod, "_gather_overview_inputs", gather)
    return seen


def test_a_solo_session_gets_the_rule_file_pinned_to_its_start(overview_on):
    members = kai_mod._data_overview_members(_session())
    assert list(members) == [ARCNAME]
    text = members[ARCNAME].decode("utf-8")
    assert "### `orders`" in text
    assert "2026-09-30 08:00 UTC" in text
    assert overview_on.as_of == STARTED


def test_the_switch_off_ships_nothing(overview_on, monkeypatch):
    monkeypatch.setattr(kai_mod, "_data_overview_enabled", lambda: False)
    assert kai_mod._data_overview_members(_session()) == {}


@pytest.mark.parametrize(
    "session",
    [
        None,
        _session(is_co_session=True),
        _session(user_email=""),
        _session(started_at=None),
    ],
)
def test_anything_but_a_plain_solo_session_ships_nothing(overview_on, session):
    assert kai_mod._data_overview_members(session) == {}


def test_an_agent_that_narrows_its_caller_ships_nothing(overview_on, monkeypatch):
    import app.chat.session_identity as ident

    monkeypatch.setattr(ident, "content_principal", lambda session, owner: object())
    monkeypatch.setattr(ident, "narrows_the_caller", lambda principal, owner: True)
    owner = {"id": "u1", "email": "analyst@example.com"}
    assert kai_mod._data_overview_members(_session(agent_id="a1"), None, owner) == {}
    assert kai_mod._data_overview_members(_session(agent_id="a1"), None, None) == {}


def test_a_passthrough_agent_of_its_own_owner_gets_the_file(overview_on, monkeypatch):
    import app.chat.session_identity as ident

    monkeypatch.setattr(ident, "content_principal", lambda session, owner: object())
    monkeypatch.setattr(ident, "narrows_the_caller", lambda principal, owner: False)
    owner = {"id": "u1", "email": "analyst@example.com"}
    assert ARCNAME in kai_mod._data_overview_members(_session(agent_id="a1"), None, owner)


def test_an_unknown_user_or_an_empty_overview_ships_nothing(overview_on, monkeypatch):
    monkeypatch.setattr(kai_mod, "_overview_user", lambda email, conn: None)
    assert kai_mod._data_overview_members(_session()) == {}
    monkeypatch.setattr(kai_mod, "_overview_user", lambda email, conn: {"id": "u1", "email": email})
    monkeypatch.setattr(kai_mod, "_gather_overview_inputs", lambda user, conn, *, as_of: None)
    assert kai_mod._data_overview_members(_session()) == {}


def test_a_failure_while_gathering_ships_nothing_and_does_not_raise(overview_on, monkeypatch):
    def boom(user, conn, *, as_of):
        raise RuntimeError("registry unavailable")

    monkeypatch.setattr(kai_mod, "_gather_overview_inputs", boom)
    assert kai_mod._data_overview_members(_session()) == {}


def test_two_builds_for_one_session_are_byte_identical(overview_on):
    assert kai_mod._data_overview_members(_session()) == kai_mod._data_overview_members(_session())


def test_the_prompt_is_told_only_when_the_file_really_shipped(monkeypatch):
    seen = []

    def render(user_email, *, has_cli, now, data_overview=False, **kw):
        seen.append(data_overview)
        return "prompt"

    import app.chat.workspace_prompt as wp

    monkeypatch.setattr(wp, "render_sandbox_workspace_prompt", render)
    monkeypatch.setattr(kai_mod, "_editor_prompt_overrides_a_git_template", lambda: False)
    session = _session()
    kai_mod._workspace_prompt_for(session, data_overview=True)
    kai_mod._workspace_prompt_for(session)
    assert seen == [True, False]


def _archive_members(session) -> dict[str, bytes]:
    import io
    import tarfile

    archive = kai_mod._build_workspace_archive(session)
    assert archive is not None
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}


def _real_session():
    import uuid

    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4())
    )


def test_the_built_archive_carries_the_overview_only_with_the_switch_on(seeded_app, monkeypatch):
    session = _real_session()
    assert ARCNAME not in _archive_members(session), "off by default"

    monkeypatch.setattr(kai_mod, "_data_overview_enabled", lambda: True)
    monkeypatch.setattr(
        kai_mod,
        "_gather_overview_inputs",
        lambda user, conn, *, as_of: OverviewInputs(
            user_email=user["email"],
            as_of=as_of,
            ranking="none",
            listed=(OverviewTable("orders", "materialized", "duckdb", "Orders."),),
        ),
    )
    members = _archive_members(session)
    assert b"- `orders` (materialized)" in members[ARCNAME]
    assert "CLAUDE.md" in members, "the prompt still ships beside it"


def test_semantic_files_ride_along_with_the_overview(overview_on, monkeypatch):
    seen = {}

    def rows(user, conn):
        return [{"slug": "finance", "content_hash": "h1", "document_json": {"semantic_model": [{"name": "finance"}]}}]

    def render(model_rows, *, generated_at, **kw):
        seen["generated_at"] = generated_at
        return {"finance/_brief.md": "# finance\n", "finance/tables/orders.yml": "name: orders\n"}

    monkeypatch.setattr(kai_mod, "_semantic_rows_for", rows)
    monkeypatch.setattr(kai_mod, "_render_semantic_cache", render)
    members = kai_mod._data_overview_members(_session())
    assert members["semantic/finance/_brief.md"] == b"# finance\n"
    assert members["semantic/finance/tables/orders.yml"] == b"name: orders\n"
    assert seen["generated_at"] == "2026-09-30T08:00:00Z", "stamped with the session start, never the render time"


def test_a_failing_semantic_render_keeps_the_overview(overview_on, monkeypatch):
    def boom(user, conn):
        raise RuntimeError("semantic_models unavailable")

    monkeypatch.setattr(kai_mod, "_semantic_rows_for", boom)
    members = kai_mod._data_overview_members(_session())
    assert list(members) == [ARCNAME]


def test_a_relpath_that_escapes_its_directory_is_dropped(overview_on, monkeypatch):
    monkeypatch.setattr(kai_mod, "_semantic_rows_for", lambda user, conn: [{"slug": "x"}])
    monkeypatch.setattr(
        kai_mod,
        "_render_semantic_cache",
        lambda rows, *, generated_at, **kw: {"../outside.md": "x", "/abs.md": "x", "ok/_brief.md": "fine"},
    )
    members = kai_mod._data_overview_members(_session())
    assert "semantic/ok/_brief.md" in members
    assert not any(".." in name or name.startswith("semantic//") for name in members)
    assert len([n for n in members if n.startswith("semantic/")]) == 1


def test_the_real_cache_renderer_roots_every_path_at_the_slug_and_takes_the_stamp():
    rows = [
        {
            "slug": "finance",
            "content_hash": "h1",
            "document_json": {
                "semantic_model": [{"name": "finance", "datasets": [{"name": "orders", "source": "orders"}]}]
            },
        }
    ]
    out = kai_mod._render_semantic_cache(rows, generated_at="2026-09-30T08:00:00Z")
    assert out and all(path.startswith("finance/") for path in out)
    assert all("generated_at: 2026-09-30T08:00:00Z" in text for text in out.values())


def test_a_failing_semantic_render_drops_the_model_from_the_overview(overview_on, monkeypatch):
    from app.chat.data_overview import OverviewModel

    def gather(user, conn, *, as_of):
        return OverviewInputs(
            user_email=user["email"],
            as_of=as_of,
            ranking="user",
            detailed=(OverviewTable("orders", "materialized", "duckdb", "Orders."),),
            models=(OverviewModel("finance", "Finance"),),
        )

    def boom(rows, *, generated_at, **kw):
        raise RuntimeError("render failed")

    monkeypatch.setattr(kai_mod, "_gather_overview_inputs", gather)
    monkeypatch.setattr(kai_mod, "_semantic_rows_for", lambda user, conn: [{"slug": "finance"}])
    monkeypatch.setattr(kai_mod, "_render_semantic_cache", boom)
    text = kai_mod._data_overview_members(_session())[ARCNAME].decode("utf-8")
    assert "semantic/finance/" not in text


def test_only_models_whose_files_were_packed_are_listed(overview_on, monkeypatch):
    from app.chat.data_overview import OverviewModel

    def gather(user, conn, *, as_of):
        return OverviewInputs(
            user_email=user["email"],
            as_of=as_of,
            ranking="user",
            detailed=(OverviewTable("orders", "materialized", "duckdb", "Orders."),),
            models=(OverviewModel("finance", "Finance"), OverviewModel("hr", "HR")),
        )

    monkeypatch.setattr(kai_mod, "_gather_overview_inputs", gather)
    monkeypatch.setattr(kai_mod, "_semantic_rows_for", lambda user, conn: [{"slug": "finance"}])
    monkeypatch.setattr(
        kai_mod, "_render_semantic_cache", lambda rows, *, generated_at, **kw: {"finance/_brief.md": "x"}
    )
    text = kai_mod._data_overview_members(_session())[ARCNAME].decode("utf-8")
    assert "semantic/finance/" in text
    assert "semantic/hr/" not in text


def test_the_overview_replaces_only_the_template_model_directories_it_packed():
    from pathlib import Path

    paths = {
        "semantic/finance/_brief.md": Path("a"),
        "semantic/internal-guide/_brief.md": Path("b"),
        "CLAUDE.md": Path("c"),
    }
    members = {ARCNAME: b"x", "semantic/finance/_brief.md": b"y"}
    kept = kai_mod._paths_without_replaced_semantic(paths, members)
    assert sorted(kept) == ["CLAUDE.md", "semantic/internal-guide/_brief.md"]


def test_the_built_archive_teaches_views_only_with_the_chat_views_switch(seeded_app, monkeypatch):
    from app import switches

    session = _real_session()
    assert b"## Interactive views" not in _archive_members(session)["CLAUDE.md"]
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "chat_views" or real(name))
    assert _archive_members(session)["CLAUDE.md"].count(b"## Interactive views") == 1
