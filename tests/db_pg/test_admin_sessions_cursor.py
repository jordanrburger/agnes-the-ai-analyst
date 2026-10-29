from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta

import pytest

from app.cursor import encode_key_cursor

WALK_SORTS = ["started_at", "ended_at", "tool_calls", "primary_model"]

BASE = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)


def _seed(repo, name: str, *, minute: int | None, value: int, model: str | None) -> None:
    started = None if minute is None else BASE + timedelta(minutes=minute)
    repo.upsert_summary(
        {
            "session_file": f"{name[0]}dir/{name}.jsonl",
            "session_id": name,
            "username": f"{name[0]}@test.com",
            "started_at": started,
            "ended_at": started,
            "uploaded_at": BASE + timedelta(minutes=minute or 0),
            "active_seconds": value,
            "wall_seconds": value,
            "user_messages": 1,
            "assistant_messages": 1,
            "tool_calls": value,
            "tool_errors": value % 2,
            "primary_model": model,
            "input_tokens": value,
            "output_tokens": 0,
        },
        processor_version=1,
    )


def _seed_window(repo) -> list[str]:
    rows = [
        ("alpha", 0, 3, "m1"),
        ("bravo", 0, 3, "m1"),
        ("charlie", 0, 3, None),
        ("delta", 5, 1, "m2"),
        ("echo", 7, 1, "m2"),
        ("foxtrot", 7, 2, None),
        ("golf", None, 2, "m1"),
        ("hotel", None, 4, "m3"),
        ("india", 9, 4, "m3"),
        ("juliet", 11, 5, "m1"),
        ("kilo", 13, 5, "m2"),
    ]
    for name, minute, value, model in rows:
        _seed(repo, name, minute=minute, value=value, model=model)
    return [f"{name[0]}dir/{name}.jsonl" for name, *_ in rows]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _get(app, **params):
    return app["client"].get("/api/admin/sessions/list", headers=_h(app["admin_token"]), params=params)


@pytest.mark.parametrize("direction", ["asc", "desc"])
@pytest.mark.parametrize("sort_col", WALK_SORTS)
def test_cursor_walk_returns_every_session_once_while_rows_arrive(seeded_app_both, sort_col, direction):
    from src.repositories import usage_repo

    repo = usage_repo()
    seeded = _seed_window(repo)
    sort = f"{sort_col}:{direction}"
    offset_order = [r["session_file"] for r in _get(seeded_app_both, sort=sort, limit=200).json()["rows"]]
    assert sorted(offset_order) == sorted(seeded)

    walked: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"sort": sort, "limit": 3, **({"cursor": cursor} if cursor else {})}
        body = _get(seeded_app_both, **params).json()
        walked += [r["session_file"] for r in body["rows"]]
        pages += 1
        if pages == 1:
            _seed(repo, "lima", minute=-30, value=0, model="m0")
            _seed(repo, "mike", minute=60, value=9, model="m9")
            _seed(repo, "november", minute=None, value=9, model=None)
        cursor = body["next_cursor"]
        if cursor is None:
            break
        assert pages < 20

    assert len(walked) == len(set(walked))
    assert [f for f in walked if f in seeded] == offset_order


def test_cursor_pages_through_ties_without_skipping_or_repeating(seeded_app_both):
    from src.repositories import usage_repo

    seeded = _seed_window(usage_repo())
    walked: list[str] = []
    cursor = None
    while True:
        body = _get(seeded_app_both, sort="tool_errors:desc", limit=1, **({"cursor": cursor} if cursor else {})).json()
        walked += [r["session_file"] for r in body["rows"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert sorted(walked) == sorted(seeded)
    assert len(walked) == len(set(walked))


def test_next_offset_is_null_past_the_cap_and_the_cursor_goes_on(seeded_app_both, monkeypatch):
    from app.api import admin_sessions
    from src.repositories import usage_repo

    _seed_window(usage_repo())
    monkeypatch.setattr(admin_sessions, "MAX_LIST_OFFSET", 4)

    at_cap = _get(seeded_app_both, limit=2, offset=2).json()
    assert at_cap["next_offset"] == 4
    past_cap = _get(seeded_app_both, limit=2, offset=4).json()
    assert past_cap["next_offset"] is None
    rest = _get(seeded_app_both, limit=200, cursor=past_cap["next_cursor"]).json()
    assert len(rest["rows"]) == 11 - 6
    assert rest["next_cursor"] is None and rest["next_offset"] is None


def test_the_cursor_keeps_the_first_pages_window(seeded_app_both):
    from src.repositories import usage_repo

    _seed_window(usage_repo())
    first = _get(seeded_app_both, limit=4, since_minutes=10080).json()
    rest = _get(seeded_app_both, limit=200, since_minutes=1, cursor=first["next_cursor"]).json()
    assert len(rest["rows"]) == 11 - 4
    assert rest["total"] == 11


def test_telemetry_query_next_offset_is_null_past_the_cap(seeded_app_both, monkeypatch):
    from app.api import admin_usage_summary
    from src.repositories import usage_repo

    when = datetime.now(UTC) - timedelta(hours=1)
    usage_repo().upsert_events(
        [
            {
                "id": f"ev{i}",
                "session_id": "s",
                "session_file": "a/s.jsonl",
                "username": "a@test.com",
                "event_type": "tool_use",
                "tool_name": "Bash",
                "is_error": False,
                "source": "claude_code",
                "occurred_at": when,
            }
            for i in range(5)
        ],
        processor_version=1,
    )
    monkeypatch.setattr(admin_usage_summary, "MAX_QUERY_OFFSET", 2)
    client, headers = seeded_app_both["client"], _h(seeded_app_both["admin_token"])

    def next_offset(offset: int):
        r = client.get("/api/admin/telemetry/query", headers=headers, params={"limit": 1, "offset": offset})
        assert r.status_code == 200, r.text
        return r.json()["next_offset"]

    assert next_offset(1) == 2
    assert next_offset(2) is None


def _raw_cursor(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


SINCE = "2026-01-01T00:00:00+00:00"


def _key(
    sort_col: str,
    direction: str,
    value,
    session_file="a/b.jsonl",
    since: str = SINCE,
    raw_value: str | None = None,
    anchor: str = "uploaded",
) -> str:
    return encode_key_cursor(
        [
            sort_col,
            direction,
            anchor,
            since,
            raw_value if raw_value is not None else json.dumps(value),
            json.dumps(session_file),
        ]
    )


@pytest.mark.parametrize(
    ("sort", "cursor"),
    [
        ("started_at:desc", "not a cursor!"),
        ("started_at:desc", _raw_cursor("o:5")),
        ("started_at:desc", _raw_cursor("t:started_at\x1fDESC")),
        ("started_at:desc", _key("username", "DESC", "a")),
        ("started_at:desc", _key("started_at", "ASC", SINCE)),
        ("started_at:desc", _key("started_at", "DESC", 5)),
        ("started_at:desc", _key("started_at", "DESC", "yesterday")),
        ("started_at:desc", _key("started_at", "DESC", SINCE, since="soon")),
        ("started_at:desc", _key("started_at", "DESC", SINCE, session_file=7)),
        ("started_at:desc", _key("started_at", "DESC", None, raw_value="{")),
        ("tool_calls:desc", _key("tool_calls", "DESC", 2**63)),
        ("tool_calls:desc", _key("tool_calls", "DESC", True)),
        ("username:desc", _key("username", "DESC", 3)),
        ("username:desc", _key("username", "DESC", "a\x00b")),
        ("started_at:desc", _key("started_at", "DESC", SINCE, anchor="started")),
        ("started_at:desc", _key("started_at", "DESC", SINCE, since="2026-01-01T00:00:00")),
        ("started_at:desc", _key("started_at", "DESC", None, raw_value="[" * 5000)),
    ],
)
def test_a_bad_cursor_is_a_400(seeded_app_both, sort, cursor):
    r = _get(seeded_app_both, sort=sort, cursor=cursor)
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["error"] == "invalid_cursor"


def test_a_well_formed_cursor_of_the_same_shape_is_accepted(seeded_app_both):
    assert _get(seeded_app_both, sort="started_at:desc", cursor=_key("started_at", "DESC", SINCE)).status_code == 200


def test_every_listing_sort_has_a_cursor_kind():
    from app.api.admin_sessions import _SORT_KINDS
    from src.repositories.usage import UsageRepository
    from src.repositories.usage_pg import _SESSION_SORT_KEYS

    assert set(_SORT_KINDS) == set(UsageRepository._SESSION_SORT_KEYS) == set(_SESSION_SORT_KEYS)


def test_cursor_and_offset_together_is_a_400(seeded_app_both):
    from src.repositories import usage_repo

    _seed_window(usage_repo())
    first = _get(seeded_app_both, limit=2).json()
    r = _get(seeded_app_both, limit=2, offset=2, cursor=first["next_cursor"])
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["error"] == "invalid_query"
