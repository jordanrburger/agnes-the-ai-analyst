from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
_FILE = next((REPO_ROOT / "migrations" / "versions").glob("*_clear_false_outside_marks.py"))
_SOURCE = _FILE.read_text()
_THIS = re.search(r'^revision = "([^"]+)"', _SOURCE, re.M).group(1)
_PREV = re.search(r'^down_revision = "([^"]+)"', _SOURCE, re.M).group(1)
T0 = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _mark(conn, session: str, kind: str, label: str, at: datetime, cleared: bool = False) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO chat_outside_content (id, session_id, source_kind, source_label, first_seen_at, cleared_at) "
            "VALUES (:id, :s, :k, :l, :at, :cleared)"
        ),
        {
            "id": f"{session}:{label}:{at.isoformat()}",
            "s": session,
            "k": kind,
            "l": label,
            "at": at,
            "cleared": at if cleared else None,
        },
    )


def _value(conn, session: str, digest: bytes, kind: str, label: str, at: datetime) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO chat_outside_values (session_id, value_hash, kind, source_kind, source_label, first_seen_at) "
            "VALUES (:s, :h, 'email', :k, :l, :at)"
        ),
        {"s": session, "h": digest, "k": kind, "l": label, "at": at},
    )


def test_only_marks_of_trusted_copilot_tools_are_dropped(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    later = T0 + timedelta(minutes=5)
    with pg_engine.begin() as conn:
        _mark(conn, "s1", "unknown", "agnes-core-agent_settings_get", T0)
        _mark(conn, "s1", "unknown", "agnes-foundation-agent_list", T0, cleared=True)
        _mark(conn, "s1", "unknown", "view_image", T0)
        _mark(conn, "s1", "unknown", "bash", T0)
        _mark(conn, "s1", "unknown", "agnes-foundation-apify_call_actor", T0)
        _mark(conn, "s1", "unknown", "agnes-foundation-data_app_action_call", T0)
        _mark(conn, "s1", "unknown", "agnes-foundation-vendor_do_thing", T0)
        _mark(conn, "s1", "unknown", "agnes-query", T0)
        _mark(conn, "s1", "web", "agnes-core-agent_list", T0)
        _value(conn, "s1", b"\x01" * 8, "unknown", "agnes-core-agent_settings_get", T0)
        _value(conn, "s1", b"\x02" * 8, "unknown", "bash", T0)
        _mark(conn, "s2", "unknown", "agnes-core-agent_list", T0)
        _mark(conn, "s2", "web", "example.com", later)
        _value(conn, "s2", b"\x03" * 8, "unknown", "agnes-core-agent_list", T0)
        _mark(conn, "s3", "web", "example.com", T0)
        _mark(conn, "s3", "unknown", "agnes-core-agent_list", later)
        _value(conn, "s3", b"\x04" * 8, "unknown", "agnes-core-agent_list", later)

    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        marks = set(conn.execute(sa.text("SELECT session_id, source_kind, source_label FROM chat_outside_content")))
        values = {bytes(r[0]) for r in conn.execute(sa.text("SELECT value_hash FROM chat_outside_values"))}
    assert marks == {
        ("s1", "unknown", "bash"),
        ("s1", "unknown", "agnes-foundation-apify_call_actor"),
        ("s1", "unknown", "agnes-foundation-data_app_action_call"),
        ("s1", "unknown", "agnes-foundation-vendor_do_thing"),
        ("s1", "unknown", "agnes-query"),
        ("s1", "web", "agnes-core-agent_list"),
        ("s2", "web", "example.com"),
        ("s3", "web", "example.com"),
    }
    assert values == {b"\x01" * 8, b"\x02" * 8, b"\x03" * 8}


def test_every_dropped_label_classifies_as_trusted_without_arguments():
    import importlib.util

    from app.chat.outside_content import canonical_tool_name, classify_result

    spec = importlib.util.spec_from_file_location("false_outside_marks", _FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    removed = {"agent_builder_propose", "data_app_signals", "data_app_signals_follow", "data_app_signals_publish"}
    for label in module._false_labels():
        if label.removeprefix("agnes-core-").removeprefix("agnes-foundation-") in removed:
            continue
        assert all(s.trusted for s in classify_result(canonical_tool_name(label), {}, "")), label
