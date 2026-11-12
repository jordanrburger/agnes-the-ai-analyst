from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

SECRET = "zz-note-text-8e41"
CUTOFF = "2026-10-28T22:40:49Z"
BEFORE = datetime(2026, 10, 1, tzinfo=UTC)


class _Labeller:
    model = "claude-haiku-5-5"

    def __init__(self) -> None:
        self.calls = 0
        self.agent: dict | None = None

    def extract_json(self, *, prompt: str, **_: object) -> dict:
        self.calls += 1
        if "brother" in prompt:
            from src.repositories import memory_notes_repo
            from tests._notebook import reader_of

            memory_notes_repo().update_content("edited", "The user prefers tables.", reader=reader_of(self.agent))
            return {"category": "another_persons_life"}
        if "diagnosed" in prompt:
            return {"category": "health"}
        return {"category": "another_persons_life" if "sister" in prompt else "none"}


def _signal(statement: str) -> str:
    from src.corporate_memory.personal_capture import content_hash
    from src.db_pg import get_engine
    from src.repositories import memory_signals_repo

    memory_signals_repo().record_personal_signals(
        source="chat",
        thread_id="t1",
        conversation_end=BEFORE,
        prompt_version=6,
        rows=[
            {
                "signal_ordinal": 0,
                "user_id": "analyst1",
                "owner_user_id": "analyst1",
                "signal_kind": "user_stated_self",
                "subject": "s",
                "statement": statement,
                "evidence_quote": "I said it",
                "evidence_turn_ids": [0],
                "audience_hint": "personal",
                "entities": [],
                "pii_findings": [],
                "model": "m",
                "content_hash": content_hash(statement),
            }
        ],
    )
    with get_engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT id FROM memory_signals WHERE statement = :s"), {"s": statement}
        ).scalar_one()


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("personal memory is Postgres-only")
    import app.api.admin_memory_notes as route
    from src.corporate_memory import sensitive_note_screen
    from src.db_pg import get_engine
    from src.repositories import agents_repo
    from tests._notebook import add_note

    default = agents_repo().get_or_create_default("analyst1")
    texts = {
        "health": f"The user was diagnosed with asthma {SECRET}.",
        "other": f"The user's sister lives in Lisbon {SECRET}.",
        "token": f"The user's dashboard id is a1b2c3d4e5f6g7h8i9j0k1 {SECRET}.",
        "clean": f"The user prefers short answers {SECRET}.",
        "edited": f"The user's brother lives in Porto {SECRET}.",
        "late": f"The user takes insulin {SECRET}.",
    }
    for key, text in texts.items():
        add_note(default, key, text, status="active", origin="observed", captured_signal_id=_signal(text))
    add_note(default, "typed", f"The user was diagnosed with asthma, typed {SECRET}.", status="active")
    waiting = f"The user was diagnosed with asthma, waiting {SECRET}."
    add_note(default, "waiting", waiting, status="pending", origin="observed", captured_signal_id=_signal(waiting))
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE memory_items SET created_at = :at WHERE id IN ('health', 'other', 'token', 'clean', 'edited', 'typed', 'waiting')"),
            {"at": BEFORE},
        )
    labeller = _Labeller()
    labeller.agent = default
    monkeypatch.setattr(route, "switch_value", lambda name: True)
    monkeypatch.setattr(sensitive_note_screen, "_label_model", lambda: labeller)
    env = seeded_app_both
    return {
        "client": env["client"],
        "admin": {"Authorization": f"Bearer {env['admin_token']}"},
        "analyst": {"Authorization": f"Bearer {env['analyst_token']}"},
        "agent": default,
        "labeller": labeller,
    }


def _screen(world, headers=None, **body):
    return world["client"].post(
        "/api/admin/memory/notes/screen", json={"before": CUTOFF, **body}, headers=headers or world["admin"]
    )


def _statuses(world) -> dict[str, str]:
    from tests._notebook import notes

    return {note["id"]: note["status"] for note in notes(world["agent"])}


def test_a_screen_estimates_first_and_archives_only_notes_the_model_labels_sensitive(world):
    assert _screen(world, world["analyst"], label=True, archive=True).status_code == 403

    free = _screen(world)
    assert free.status_code == 200, free.text
    report = free.json()
    assert (report["screened"], report["term_hits"], report["flagged"]) == (5, {"health": 1, "secrets": 1}, 0)
    assert (report["labelling"]["notes"], report["labelling"]["ran"]) == (5, False)
    assert report["labelling"]["estimated_usd"] > 0
    assert world["labeller"].calls == 0
    assert _screen(world, archive=True).status_code == 422

    swept = _screen(world, label=True, archive=True).json()
    assert world["labeller"].calls == 5
    assert swept["categories"] == {"another_persons_life": 2, "health": 1}
    assert (swept["archived"], swept["notified_owners"]) == (2, 1)
    assert _statuses(world) == {
        "health": "archived",
        "other": "archived",
        "token": "active",
        "clean": "active",
        "edited": "active",
        "late": "active",
        "typed": "active",
        "waiting": "pending",
    }
    again = _screen(world, label=True, archive=True).json()
    assert (again["screened"], again["archived"], again["notified_owners"]) == (3, 0, 0)


def test_no_output_path_carries_a_notes_text(world, caplog, monkeypatch):
    from typer.testing import CliRunner

    import cli.commands.admin_memory_notes as cli_notes
    from cli.main import app as cli_app
    from src.db_pg import get_engine

    monkeypatch.setattr(
        cli_notes, "api_post", lambda path, json, timeout: world["client"].post(path, json=json, headers=world["admin"])
    )
    caplog.set_level(logging.DEBUG)
    response = _screen(world, label=True, archive=True)
    cli = CliRunner().invoke(cli_app, ["admin", "memory", "notes", "screen", "--before", CUTOFF, "--label"])
    assert cli.exit_code == 0, cli.output
    with get_engine().connect() as conn:
        audit = conn.execute(
            sa.text("SELECT action, resource, params::text FROM audit_log WHERE action LIKE 'memory.sensitive%'")
        ).all()
        inbox = conn.execute(
            sa.text("SELECT title, body FROM notifications WHERE kind = 'memory_sensitive_archive'")
        ).all()
    assert sorted(row[0] for row in audit).count("memory.sensitive_note_archive") == 2
    assert len(inbox) == 1
    assert "health" not in repr(inbox) and "another_persons_life" not in repr(inbox)
    for output in (response.text, cli.output, repr(audit), repr(inbox), caplog.text):
        assert SECRET not in output
