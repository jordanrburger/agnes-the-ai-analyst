"""GET /api/library — the normative Library wire shape (spec §5.1)."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import uuid

import pytest

from app.auth.jwt import create_access_token


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    """Two Library rows guaranteed for `analyst1` (our "member" caller): two
    collections they own, so paging tests have somewhere to go (task-2-review
    Finding 7 — a single-row fixture made the second page of every paging
    test conditional on `next_cursor`, which could be falsy)."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for name in ("Fixture Collection One", "Fixture Collection Two"):
        r = seeded_app["client"].post(
            "/api/collections",
            json={"name": name},
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
        assert r.status_code == 201, r.text
    return seeded_app


def _get(seeded, **params):
    r = seeded["client"].get(
        "/api/library", params=params, headers={"Authorization": f"Bearer {seeded['analyst_token']}"}
    )
    assert r.status_code == 200, r.text
    return r.json()


def _mint_user_pat(user_id: str, email: str, *, surface: str = "all") -> str:
    """Mint a real user PAT the same way `tests/test_agent_reads_on_pat.py`
    does — a genuine `pat_resolver` round trip, not a hand-built dict."""
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="test-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface=surface,
    )
    return jwt_token


def _mint_agent_pat(user_id: str, email: str, agent_id: str) -> str:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id=user_id, email=email, token_id=token_id, typ="agent_pat", extra_claims={"agent_id": agent_id}
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="test-agent-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )
    return jwt_token


def test_top_level_shape(client):
    body = _get(client)
    # Pinned exactly, not `>=` (task-2-review Minor 6): the spec's envelope
    # is closed apart from the `load_errors` addition (ruling, fix round 1),
    # so an accidental `rows` / `library_items` leak must fail this test.
    assert set(body) == {"generated_for", "definitions", "counts", "tabs", "next_cursor", "load_errors"}
    assert set(body["generated_for"]) == {"account_id", "instance_id", "credential"}
    assert set(body["definitions"]) == {"semantic_models", "metrics", "glossary_terms", "browse_path"}
    assert set(body["counts"]) == {"knowledge", "capabilities", "in_stack"}
    assert body["load_errors"] == []


def test_definitions_default_when_the_caller_has_no_semantic_layer_content(client):
    """task-2-review Finding 12: the fixture seeds no semantic model/metrics/
    glossary content, so `library_definitions` is genuinely `{}` here — this
    pins the `_wire_definitions` empty-input branch the review found
    untested, not just its happy path."""
    body = _get(client)
    assert body["definitions"] == {
        "semantic_models": 0,
        "metrics": 0,
        "glossary_terms": 0,
        "browse_path": "/semantic-layer",
    }


def test_row_shape_is_the_spec_row(client):
    body = _get(client)
    rows = [r for t in body["tabs"] for s in t["sections"] for r in s["rows"]]
    assert rows, "the seeded analyst should see at least one Library row"
    for row in rows:
        assert set(row) == {
            "key",
            "kind",
            "id",
            "backing",
            "name",
            "description",
            "owner",
            "sharing",
            "access",
            "detail_path",
        }


def test_serializer_strips_session_only_fields(client):
    body = _get(client)
    raw = repr(body)
    # Matched as a dict KEY (`'name':`), not a bare substring — "search" also
    # occurs legitimately inside row copy ("searchable by your agents"), so a
    # naive `in raw` check would false-positive on content, not structure.
    for leaked in ("search", "stack_endpoint", "extra_search", "owner_key", "age_buckets"):
        assert f"'{leaked}':" not in raw, f"{leaked} is a page-only field and must not leave the server"


def test_tab_filter_restricts_the_response(client):
    body = _get(client, tab="knowledge")
    assert [t["key"] for t in body["tabs"]] == ["knowledge"]


def test_unsupported_tab_is_a_typed_400(client):
    r = client["client"].get(
        "/api/library",
        params={"tab": "not-a-real-tab"},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_query"


def test_unsupported_section_is_a_typed_400(client):
    r = client["client"].get(
        "/api/library",
        params={"section": "not-a-real-section"},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_query"


def test_unsupported_filter_kind_is_a_typed_400(client):
    r = client["client"].get(
        "/api/library",
        params={"filter": "kind=not-a-real-kind"},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_query"


def test_limit_over_the_ceiling_is_a_typed_400_not_a_bare_422(client):
    """task-2-review Finding 9: FastAPI's own `le=` validation answers a
    bare 422 the CLI's typed-error renderer cannot parse. The route checks
    the ceiling itself instead, so this is `400 invalid_query` like every
    other query-shape error."""
    r = client["client"].get(
        "/api/library",
        params={"limit": 99999},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_query"


def test_a_malformed_cursor_is_a_typed_400(client):
    r = client["client"].get(
        "/api/library",
        params={"cursor": "not-a-cursor"},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_cursor"


def test_limit_and_cursor_page(client):
    """Unconditional (task-2-review Minor 7): the fixture now seeds two
    rows, so `limit=1` always has a second page to prove disjoint."""
    page1 = _get(client, limit=1)
    rows1 = [r for t in page1["tabs"] for s in t["sections"] for r in s["rows"]]
    assert len(rows1) == 1
    assert page1["next_cursor"], "fixture seeds 2+ rows; a 1-row page must always have a next_cursor"
    page2 = _get(client, limit=1, cursor=page1["next_cursor"])
    rows2 = [r for t in page2["tabs"] for s in t["sections"] for r in s["rows"]]
    assert rows2
    assert rows2[0]["key"] != rows1[0]["key"]


def _new_collection(client, name: str) -> str:
    r = client["client"].post(
        "/api/collections",
        json={"name": name},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _page_keys(body: dict) -> list[str]:
    return [r["key"] for t in body["tabs"] for s in t["sections"] for r in s["rows"]]


def test_a_row_added_between_pages_does_not_repeat_the_previous_page(client):
    """Devin #2529 round 7: the cursor was an offset into a result set the
    server rebuilds per request, so a row inserted before the boundary
    pushed everything down and page two re-served page one's row."""
    for i in range(3):
        _new_collection(client, f"Paging Fixture {i}")

    page1 = _get(client, limit=2)
    keys1 = _page_keys(page1)
    assert len(keys1) == 2 and page1["next_cursor"]

    # A row that sorts BEFORE the boundary (collections are named/ordered
    # so this lands early) — with an offset cursor this shifted the list.
    _new_collection(client, "AAA Inserted Between Pages")

    page2 = _get(client, limit=2, cursor=page1["next_cursor"])
    keys2 = _page_keys(page2)
    assert not (set(keys1) & set(keys2)), f"page two repeated page one's rows: {set(keys1) & set(keys2)}"


def test_a_removed_boundary_row_still_pages_forward(client):
    """The other half: the row the cursor names disappears between pages.
    Paging must continue near where it left off, never restart from the
    top."""
    made = [_new_collection(client, f"Removal Fixture {i}") for i in range(4)]
    page1 = _get(client, limit=2)
    keys1 = _page_keys(page1)
    boundary_id = keys1[-1].split(":", 1)[1]
    assert page1["next_cursor"]

    if boundary_id in made:
        r = client["client"].delete(
            f"/api/collections/{boundary_id}",
            headers={"Authorization": f"Bearer {client['analyst_token']}"},
        )
        assert r.status_code in (200, 204), r.text

    page2 = _get(client, limit=2, cursor=page1["next_cursor"])
    keys2 = _page_keys(page2)
    assert keys2, "paging must continue after the boundary row vanished"
    assert keys2[0] not in keys1[:-1], "a deleted boundary row must not restart the traversal"


def test_full_traversal_returns_every_row_exactly_once(client):
    for i in range(5):
        _new_collection(client, f"Traversal Fixture {i}")
    seen: list[str] = []
    cursor = None
    for _ in range(20):
        body = _get(client, limit=2, **({"cursor": cursor} if cursor else {}))
        seen.extend(_page_keys(body))
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert cursor is None
    assert len(seen) == len(set(seen)), "a row was served twice"
    whole = _page_keys(_get(client, limit=200))
    assert sorted(seen) == sorted(whole)


def test_deleting_the_last_row_of_a_page_does_not_skip_its_successor(client):
    """End-to-end form of the same rule (Devin #2529 round 9): the row the
    cursor names is deleted between pages, so its successor now sits at that
    index — the successor must be the first row of page two, not the row
    after it."""
    made = [_new_collection(client, f"Successor Fixture {i}") for i in range(4)]
    whole = _page_keys(_get(client, limit=200))

    page1 = _get(client, limit=2)
    keys1 = _page_keys(page1)
    boundary = keys1[-1]
    successor = whole[whole.index(boundary) + 1]
    boundary_id = boundary.split(":", 1)[1]
    assert boundary_id in made, "the fixture must own the boundary row it deletes"

    r = client["client"].delete(
        f"/api/collections/{boundary_id}",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code in (200, 204), r.text

    page2 = _get(client, limit=2, cursor=page1["next_cursor"])
    assert _page_keys(page2)[0] == successor, "the successor of a deleted boundary row must not be skipped"


def test_a_renamed_boundary_row_does_not_swallow_the_rows_after_it(client):
    """Devin #2529 round 11, end to end: under `name_asc`, rename the last
    row of page one so it sorts to the END. Page two must continue from the
    boundary's ORIGINAL place — the rows between must still arrive."""
    for name in ("AAA one", "BBB two", "CCC three", "DDD four"):
        _new_collection(client, name)

    page1 = _get(client, limit=2, sort="name_asc", section="files")
    keys1 = _page_keys(page1)
    assert len(keys1) == 2 and page1["next_cursor"]
    boundary_id = keys1[-1].split(":", 1)[1]

    r = client["client"].patch(
        f"/api/collections/{boundary_id}",
        json={"name": "ZZZ renamed last"},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code in (200, 204), r.text

    rest: list[str] = []
    cursor = page1["next_cursor"]
    for _ in range(6):
        body = _get(client, limit=2, sort="name_asc", section="files", cursor=cursor)
        rest.extend(_page_keys(body))
        cursor = body["next_cursor"]
        if not cursor:
            break
    # Everything that was not on page one is still delivered — the renamed
    # row may come back at its new place, which is honest for a live list.
    remaining = {k for k in _page_keys(_get(client, limit=200, sort="name_asc", section="files")) if k not in keys1}
    assert remaining <= set(rest), f"rows lost by the rename: {remaining - set(rest)}"


def test_a_cursor_from_a_differently_filtered_query_is_refused(client):
    """A cursor is a position in ONE ordered list; replaying it against a
    different filter/sort/search is not a continuation."""
    _new_collection(client, "Scope Fixture")
    page1 = _get(client, limit=1)
    assert page1["next_cursor"]
    for changed in ({"query": "fixture"}, {"sort": "name_asc"}, {"tab": "knowledge"}, {"in_stack": True}):
        r = client["client"].get(
            "/api/library",
            params={"limit": 1, "cursor": page1["next_cursor"], **changed},
            headers={"Authorization": f"Bearer {client['analyst_token']}"},
        )
        assert r.status_code == 400, f"{changed} -> {r.status_code}"
        assert r.json()["detail"]["error"] == "invalid_cursor"


def test_an_offset_cursor_is_refused(client):
    from app.cursor import encode_cursor

    r = client["client"].get(
        "/api/library",
        params={"limit": 1, "cursor": encode_cursor(1)},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_cursor"


def test_the_same_cursor_still_works_for_the_same_query(client):
    """The scope binding must not be so strict that an unchanged
    continuation (the one clients actually make) is refused."""
    _new_collection(client, "Stable Fixture")
    page1 = _get(client, limit=1, sort="name_asc", tab="knowledge")
    assert page1["next_cursor"]
    page2 = _get(client, limit=1, sort="name_asc", tab="knowledge", cursor=page1["next_cursor"])
    assert _page_keys(page2)
    assert _page_keys(page2) != _page_keys(page1)


def _library_cursor(client, **params) -> str:
    page = _get(client, limit=1, **params)
    assert page["next_cursor"], "fixture must produce a second page"
    return page["next_cursor"]


def test_a_cursor_with_malformed_coordinates_is_refused_not_silently_restarted(client):
    """Devin #2529 round 8: a cursor carrying the RIGHT query fingerprint but
    unusable coordinates used to fall back to "from the start" — the one
    wrong answer a paging client cannot detect, because it looks like a
    perfectly good page one and re-serves rows already processed. An opaque
    token fails closed."""
    from app.cursor import encode_key_cursor
    from app.library_model import LibraryQuery, library_cursor_scope

    scope = library_cursor_scope(LibraryQuery(limit=1))
    broken = {
        "non_numeric_section_rank": (scope, "files", "not-a-number", "0", "files:col_1", ""),
        "non_numeric_index": (scope, "files", "0", "NaN", "files:col_1", ""),
        "negative_rank": (scope, "files", "-3", "0", "files:col_1", ""),
        "negative_index": (scope, "files", "0", "-1", "files:col_1", ""),
        "empty_row_key": (scope, "files", "0", "0", "", ""),
        "empty_section_key": (scope, "", "0", "0", "files:col_1", ""),
    }
    for name, parts in broken.items():
        r = client["client"].get(
            "/api/library",
            params={"limit": 1, "cursor": encode_key_cursor(parts)},
            headers={"Authorization": f"Bearer {client['analyst_token']}"},
        )
        assert r.status_code == 400, f"{name} -> {r.status_code}: {r.text}"
        assert r.json()["detail"]["error"] == "invalid_cursor", name


def test_a_cursor_with_the_wrong_number_of_fields_is_refused(client):
    from app.cursor import encode_key_cursor
    from app.library_model import LibraryQuery, library_cursor_scope

    scope = library_cursor_scope(LibraryQuery(limit=1))
    for parts in (
        (scope, "files", "0", "0", "files:col_1"),
        (scope, "files", "0", "0", "files:col_1", "sortval", "extra"),
        (scope,),
    ):
        r = client["client"].get(
            "/api/library",
            params={"limit": 1, "cursor": encode_key_cursor(parts)},
            headers={"Authorization": f"Bearer {client['analyst_token']}"},
        )
        assert r.status_code == 400, f"{parts} -> {r.status_code}"
        assert r.json()["detail"]["error"] == "invalid_cursor"


def test_a_corrupted_cursor_is_refused(client):
    for junk in ("bzox!!", "not-a-cursor", "%%%%"):
        r = client["client"].get(
            "/api/library",
            params={"limit": 1, "cursor": junk},
            headers={"Authorization": f"Bearer {client['analyst_token']}"},
        )
        assert r.status_code == 400, f"{junk} -> {r.status_code}"
        assert r.json()["detail"]["error"] == "invalid_cursor"


def test_a_degraded_section_is_recorded_in_load_errors(client, monkeypatch):
    """task-2-review Finding 3 (ruling): a backing-service failure must be
    visible on the wire, not silently dropped — an API caller whose read
    partially failed gets a well-formed but INCOMPLETE body otherwise, with
    nothing distinguishing it from a complete one."""

    def _boom():
        raise RuntimeError("simulated backend outage")

    monkeypatch.setattr("src.repositories.file_corpora_repo", _boom)
    body = _get(client)
    assert body["load_errors"] == [{"section": "files and collections", "error": "could not be loaded"}]


def test_unauthenticated_request_is_401(client):
    r = client["client"].get("/api/library")
    assert r.status_code == 401


def test_credential_kind_is_session_for_a_jwt_caller(client):
    body = _get(client)
    assert body["generated_for"]["credential"] == "session"


def test_credential_kind_is_user_pat_for_a_full_surface_pat(client):
    token = _mint_user_pat("analyst1", "analyst@test.com", surface="all")
    r = client["client"].get("/api/library", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    assert r.json()["generated_for"]["credential"] == "user_pat"


def test_credential_kind_is_stack_pat_for_a_stack_surface_pat(client):
    token = _mint_user_pat("analyst1", "analyst@test.com", surface="stack")
    r = client["client"].get("/api/library", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    assert r.json()["generated_for"]["credential"] == "stack_pat"


def test_agent_pat_is_refused_401_not_a_scoped_read(client):
    """task-2-rereview.md NEW-1 (ruling): an agent PAT (`typ="agent_pat"`)
    never becomes an `AgentPrincipal` — only a live `agent_session` token
    does (`app/auth/pat_resolver.py`) — so a durable agent PAT resolving
    through the generic user-dict branch would read its OWNER's whole
    Library with no scope intersection applied. Spec principle 3: a weaker
    credential gets a documented SUBSET, never more; the desktop never
    authenticates this route with an agent PAT in the first place. Replaces
    the previous "rows are not wider than the owner's" test, whose `<=`
    assertion was satisfied by equality and proved no containment at all."""
    from src.repositories import agents_repo

    agent = agents_repo().get_or_create_default("analyst1")
    token = _mint_agent_pat("analyst1", "analyst@test.com", agent["id"])
    r = client["client"].get("/api/library", headers={"Authorization": f"Bearer {token}"})
    # The ruling calls this "403"; the actual mechanism is
    # `resolve_token_to_user` returning `agent_pat_wrong_surface`, which
    # `get_current_user` maps to a blanket 401 for every resolution failure
    # (same status a wrong/expired/revoked token gets) — there is no 403
    # path here to reach. What matters, and what this test actually pins,
    # is that the request is REFUSED, not answered with owner-wide rows.
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Agent token not valid on this surface"


def test_instance_id_is_stable_across_calls(client):
    first = _get(client)["generated_for"]["instance_id"]
    second = _get(client)["generated_for"]["instance_id"]
    assert first and first == second


def test_instance_id_is_stable_across_processes(tmp_path, monkeypatch):
    """task-2-review Finding 4: two calls in the SAME process would also
    pass against a module-level `uuid4()` cached at import — exactly the
    implementation the ruling forbids. This spawns a fresh interpreter
    twice against the same DATA_DIR and proves the id survives that."""
    monkeypatch.delenv("AGNES_INSTANCE_ID", raising=False)
    env = {**__import__("os").environ, "DATA_DIR": str(tmp_path)}
    env.pop("AGNES_INSTANCE_ID", None)
    code = "from app.instance_config import get_instance_id; print(get_instance_id())"
    first = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True
    ).stdout.strip()
    second = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True
    ).stdout.strip()
    assert first and first == second
    assert (tmp_path / "state" / ".instance_id").read_text().strip() == first


def test_concurrent_first_boot_calls_yield_one_id(tmp_path, monkeypatch):
    """task-2-rereview.md residual on Finding 4: the read-or-create was not
    atomic — two callers racing on a truly fresh STATE_DIR could each
    `write_text` their own uuid4 and the last writer wins, so two replicas
    booting together could report DIFFERENT ids. `O_CREAT | O_EXCL` makes
    exactly one opener win; every other caller must read back the winner's
    value, never write its own. A `threading.Barrier` forces every thread
    to reach the `os.open` call at (as close to) the same instant."""
    import threading

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_INSTANCE_ID", raising=False)
    monkeypatch.delenv("STATE_DIR", raising=False)

    from app.instance_config import _persisted_instance_id

    n = 12
    barrier = threading.Barrier(n)
    results: list[str] = [""] * n
    errors: list[BaseException] = []

    def _call(i: int) -> None:
        try:
            barrier.wait(timeout=5)
            results[i] = _persisted_instance_id()
        except BaseException as exc:  # noqa: BLE001 - surfaced via `errors` below
            errors.append(exc)

    threads = [threading.Thread(target=_call, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not errors, errors
    assert all(results), "every caller must get a non-empty id"
    assert len(set(results)) == 1, f"concurrent first boots diverged: {set(results)}"
    assert (tmp_path / "state" / ".instance_id").read_text().strip() == results[0]


def test_instance_id_configured_in_yaml_wins_over_the_persisted_file(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_INSTANCE_ID", raising=False)
    from app import instance_config

    instance_config.reset_cache()
    monkeypatch.setattr(instance_config, "get_value", lambda *keys, default=None: "configured-instance-id")
    assert instance_config.get_instance_id() == "configured-instance-id"
