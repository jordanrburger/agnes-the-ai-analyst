from __future__ import annotations

import base64
import importlib.util
import io
import re
import threading
import zipfile

import pytest
import sqlalchemy as sa

from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal
from src.artifacts.errors import ArtifactError, InsufficientLevel, InvalidState, NotFound, SheetsDisabled
from src.artifacts.sheets.errors import SheetEngineBehind, SheetEngineBusy
from src.artifacts.sheets import engine
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user

pytestmark = [
    pytest.mark.pg_only,
    pytest.mark.skipif(importlib.util.find_spec("ironcalc") is None, reason="needs the ironcalc wheel"),
]

OWNER = {"id": "analyst1", "agent_id": None}
A1 = [{"sheet": 0, "cell": "A1", "input": "2"}]


@pytest.fixture
def store() -> FakeObjectStore:
    return FakeObjectStore()


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch, store):
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def flags(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"artifact_sheets": True, "artifact_knowledge_spaces": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: state[name] if name in state else real(name))
    return state


@pytest.fixture
def env(state_backend, seeded_app_both, flags):
    return {
        "c": seeded_app_both["client"],
        "owner": _auth(seeded_app_both["analyst_token"]),
        "other": _auth(_other_user(state_backend)),
    }


def _sql(sql: str, **params) -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        result = conn.execute(sa.text(sql), params)
        return [dict(r) for r in result.mappings()] if result.returns_rows else []


def _one(sql: str, **params):
    rows = _sql(sql, **params)
    return next(iter(rows[0].values())) if rows else None


def _drafts():
    from src.artifacts.sheets.drafts import sheet_drafts

    return sheet_drafts()


def _create(env, who="owner", **data) -> str:
    made = env["c"].post("/api/artifacts/sheets", data={"title": "Budget", **data}, headers=env[who])
    assert made.status_code == 201, made.text
    return made.json()["artifact"]["id"]


def _draft(env, aid: str, who="owner"):
    return env["c"].get(f"/api/artifacts/{aid}/sheet", headers=env[who])


def _apply(env, aid: str, cells, mid: str, *, draft=None, who="owner", **extra):
    draft = draft or _draft(env, aid).json()
    body = {"base_revision": draft["revision"], "generation": draft["generation"], "mutation_id": mid, "cells": cells}
    return env["c"].post(f"/api/artifacts/{aid}/sheet/apply", json={**body, **extra}, headers=env[who])


def _publish(env, aid: str, who="owner"):
    draft = _draft(env, aid).json()
    body = {"expected_revision": draft["revision"], "generation": draft["generation"]}
    return env["c"].post(f"/api/artifacts/{aid}/sheet/publish", json=body, headers=env[who])


def _changes(aid: str) -> int:
    return _one("SELECT count(*) FROM artifact_sheet_draft_changes WHERE artifact_id = :a", a=aid)


def _row(aid: str) -> dict | None:
    rows = _sql("SELECT * FROM artifact_sheet_drafts WHERE artifact_id = :a", a=aid)
    return rows[0] if rows else None


def _live(aid: str) -> int:
    return _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid)


def _after_engine(monkeypatch, name: str, hook) -> None:
    real = getattr(engine, name)

    def wrapped(*args, **kwargs):
        result = real(*args, **kwargs)
        hook()
        return result

    monkeypatch.setattr(engine, name, wrapped)


def _service_apply(aid: str, mid: str, *, actor=OWNER, cells=A1, revision: int = 1, generation: int = 1):
    return _drafts().apply(actor, aid, base_revision=revision, generation=generation, mutation_id=mid, cells=cells)


_SHEET1 = "xl/worksheets/sheet1.xml"


def _part(xlsx: bytes, path: str) -> str:
    return zipfile.ZipFile(io.BytesIO(xlsx)).read(path).decode()


def _with_part(xlsx: bytes, path: str, text: str) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(xlsx))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            target.writestr(info.filename, text if info.filename == path else source.read(info))
    return out.getvalue()


def _cell_pattern(ref: str) -> re.Pattern:
    return re.compile(rf'(<c r="{ref}"[^>]*>(?:<f>[^<]*</f>)?<v>)([^<]*)(</v>)')


def _cached_value(xlsx: bytes, ref: str) -> str:
    match = _cell_pattern(ref).search(_part(xlsx, _SHEET1))
    assert match, _part(xlsx, _SHEET1)[:500]
    return match.group(2)


def _with_cached_value(xlsx: bytes, ref: str, value: str) -> bytes:
    replaced, count = _cell_pattern(ref).subn(rf"\g<1>{value}\g<3>", _part(xlsx, _SHEET1))
    assert count == 1, replaced[:500]
    return _with_part(xlsx, _SHEET1, replaced)


def _as(env, principal):
    env["c"].app.dependency_overrides[get_current_user] = lambda: principal


def _clear(env):
    env["c"].app.dependency_overrides.pop(get_current_user, None)


def _agent(agent_id: str, aids: frozenset[str] = frozenset()) -> AgentPrincipal:
    from src.repositories import agents_repo

    if agents_repo().get_by_id(agent_id) is None:
        agents_repo().create(id=agent_id, owner_user_id="analyst1", name=agent_id, slug=agent_id)
    return AgentPrincipal(
        session_id="s1",
        agent_id=agent_id,
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"artifact": aids},
    )


def _draft_routes(env, aid: str, draft: dict) -> list:
    c = env["c"]
    expected = {"expected_revision": draft["revision"], "generation": draft["generation"]}
    xlsx = ("b.xlsx", b"PK\x03\x04", "application/octet-stream")
    return [
        c.get(f"/api/artifacts/{aid}/sheet"),
        c.get(f"/api/artifacts/{aid}/sheet/workbook"),
        c.get(f"/api/artifacts/{aid}/sheet/range", params={"range": "A1:B2"}),
        c.get(f"/api/artifacts/{aid}/sheet/changes", params={"since": 1, "generation": 1}),
        c.post(
            f"/api/artifacts/{aid}/sheet/apply",
            json={
                "base_revision": draft["revision"],
                "generation": draft["generation"],
                "mutation_id": "x",
                "cells": A1,
            },
        ),
        c.post(
            f"/api/artifacts/{aid}/sheet/import", data={k: str(v) for k, v in expected.items()}, files={"file": xlsx}
        ),
        c.post(f"/api/artifacts/{aid}/sheet/publish", json=expected),
        c.post(f"/api/artifacts/{aid}/sheet/reset", json={**expected, "to_version": 1}),
        c.post(f"/api/artifacts/{aid}/sheet/rebase", json=expected),
    ]


def test_a_sheet_is_created_written_read_and_published_with_its_workbook(env, store):
    aid = _create(env)
    draft = _draft(env, aid).json()
    assert (draft["revision"], draft["generation"], draft["base_version"], draft["latest_version"]) == (1, 1, 1, 1)

    cells = [{"sheet": 0, "cell": "A1", "input": "2"}, {"sheet": 0, "cell": "B1", "input": "=A1*3"}]
    written = _apply(env, aid, cells, "m1", draft=draft)
    assert written.status_code == 200, written.text
    assert written.json()["revision"] == 2 and written.json()["replayed"] is False

    read = env["c"].get(f"/api/artifacts/{aid}/sheet/range", params={"range": "A1:B1"}, headers=env["owner"])
    assert read.status_code == 200, read.text
    assert read.headers["cache-control"] == "no-store"
    assert [cell["formatted"] for cell in read.json()["rows"][0]] == ["2", "6"]

    published = _publish(env, aid)
    assert published.status_code == 200, published.text
    assert published.json()["version"] == 2 and published.json()["reader_visible"] is True
    version = _sql("SELECT * FROM artifact_versions WHERE artifact_id = :a AND number = 2", a=aid)[0]
    assert version["state"] == "live" and version["source_type"] == "sheet"
    assert store.objects[version["workbook_key"]].startswith(b"PK")
    assert b"6" in store.objects[version["html_key"]]
    after = _draft(env, aid).json()
    assert after["base_version"] == 2 and after["published_revision"] == 2

    rebased = env["c"].post(
        f"/api/artifacts/{aid}/sheet/rebase",
        json={"expected_revision": after["revision"], "generation": after["generation"]},
        headers=env["owner"],
    )
    assert rebased.status_code == 200, rebased.text
    assert _draft(env, aid).json()["published_revision"] is None


def test_a_reader_reaches_no_draft_route(env):
    """Security (R10): the draft is only served after the content-edit check."""
    aid = _create(env)
    draft = _draft(env, aid).json()
    env["c"].headers.update(env["other"])
    try:
        assert {r.status_code for r in _draft_routes(env, aid, draft)} == {404}
        _sql("UPDATE artifacts SET instance_audience = 'everyone' WHERE id = :a", a=aid)
        assert {r.status_code for r in _draft_routes(env, aid, draft)} == {403}
    finally:
        env["c"].headers.pop("Authorization", None)
    assert _row(aid)["revision"] == 1 and _changes(aid) == 0


def test_a_write_over_the_cell_limit_leaves_the_draft_untouched(env, monkeypatch):
    from app import instance_config

    aid = _create(env)
    before = _row(aid)
    real = instance_config.artifacts_limits
    monkeypatch.setattr(instance_config, "artifacts_limits", lambda: {**real(), "max_sheet_cells": 1})
    cells = [{"sheet": 0, "cell": f"A{n}", "input": str(n)} for n in range(1, 4)]
    refused = _apply(env, aid, cells, "too-many")
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["error"] == "sheet_limit"
    after = _row(aid)
    assert after["revision"] == before["revision"] and bytes(after["workbook_xlsx"]) == bytes(before["workbook_xlsx"])
    assert _changes(aid) == 0


def test_two_writers_on_the_same_revision_store_exactly_one_change(env, monkeypatch):
    """Concurrency (R3): both finish the engine work, one commit wins, the loser stores nothing."""
    aid = _create(env)
    barrier = threading.Barrier(2)
    _after_engine(monkeypatch, "apply_cells", lambda: barrier.wait(60))
    outcomes: dict[str, object] = {}

    def write(mid: str) -> None:
        try:
            outcomes[mid] = _service_apply(aid, mid, cells=[{"sheet": 0, "cell": "A1", "input": mid}])
        except ArtifactError as exc:
            outcomes[mid] = exc

    threads = [threading.Thread(target=write, args=(mid,)) for mid in ("w1", "w2")]
    [t.start() for t in threads]
    [t.join(120) for t in threads]
    errors = [o for o in outcomes.values() if isinstance(o, ArtifactError)]
    assert len(errors) == 1 and errors[0].code == "stale_revision"
    assert errors[0].extra == {"revision": 2, "generation": 1}
    assert _row(aid)["revision"] == 2 and _changes(aid) == 1


def test_a_retry_after_a_lost_response_applies_and_publishes_nothing_twice(env):
    """Atomicity (R4): the receipt of a mutation_id and the publish token answer retries."""
    aid = _create(env)
    draft = _draft(env, aid).json()
    first = _apply(env, aid, A1, "m-retry", draft=draft)
    again = _apply(env, aid, A1, "m-retry", draft=draft)
    assert first.status_code == again.status_code == 200
    assert again.json() == {**first.json(), "changed": [], "changed_truncated": False, "replayed": True}
    assert _row(aid)["revision"] == 2 and _changes(aid) == 1

    published = _publish(env, aid)
    retried = _publish(env, aid)
    assert published.status_code == retried.status_code == 200
    assert retried.json()["version"] == published.json()["version"] == 2
    assert _live(aid) == 2


def test_an_engine_result_that_lost_the_compare_and_set_is_discarded(env, monkeypatch):
    """Atomicity (R5): another write committed while the engine ran; nothing of the first is stored."""
    aid = _create(env)
    real = engine.apply_cells
    calls = {"n": 0}

    def racing(native, cells, limits):
        result = real(native, cells, limits)
        calls["n"] += 1
        if calls["n"] == 1:
            _service_apply(aid, "winner", cells=[{"sheet": 0, "cell": "A1", "input": "winner"}])
        return result

    monkeypatch.setattr(engine, "apply_cells", racing)
    with pytest.raises(ArtifactError) as refused:
        _service_apply(aid, "loser", cells=[{"sheet": 0, "cell": "A1", "input": "loser"}])
    assert refused.value.code == "stale_revision"
    assert [
        r["mutation_id"]
        for r in _sql("SELECT mutation_id FROM artifact_sheet_draft_changes WHERE artifact_id = :a", a=aid)
    ] == ["winner"]
    assert _row(aid)["revision"] == 2


def test_turning_the_switch_off_during_the_engine_work_stores_nothing(env, flags, monkeypatch):
    """Switch toggled mid-operation (R6): re-checked under the artifact lock."""
    aid = _create(env)
    _after_engine(monkeypatch, "apply_cells", lambda: flags.update(artifact_sheets=False))
    with pytest.raises(SheetsDisabled):
        _service_apply(aid, "late")
    assert _row(aid)["revision"] == 1 and _changes(aid) == 0


@pytest.mark.parametrize("change", ["trashed", "purged"])
def test_an_artifact_trashed_or_purged_during_the_engine_work_stores_nothing(env, monkeypatch, change):
    """Access revoked mid-operation (R7): a typed refusal, never an FK error."""
    from src.artifacts.service import service

    aid = _create(env)

    def lifecycle() -> None:
        service().trash(actor=OWNER, artifact_id=aid)
        if change == "purged":
            service().purge(actor=OWNER, artifact_id=aid)

    _after_engine(monkeypatch, "apply_cells", lifecycle)
    with pytest.raises((InvalidState, NotFound)):
        _service_apply(aid, "late")
    assert _changes(aid) == 0
    if change == "purged":
        assert _row(aid) is None
    else:
        assert _row(aid)["revision"] == 1


def test_a_retry_racing_its_own_commit_gets_the_receipt_not_a_conflict(env, monkeypatch):
    """Atomicity (R4): the first attempt commits between the retry's receipt lookup and its draft read."""
    from src.repositories.artifact_sheet_drafts_pg import ArtifactSheetDraftsPgRepository

    aid = _create(env)
    real = ArtifactSheetDraftsPgRepository.receipt
    first: dict = {}

    def racing(self, artifact_id, mutation_id):
        found = real(self, artifact_id, mutation_id)
        if not first:
            first["started"] = True
            first["value"] = _service_apply(aid, "m-race")
        return found

    monkeypatch.setattr(ArtifactSheetDraftsPgRepository, "receipt", racing)
    retried = _service_apply(aid, "m-race")
    assert first["value"]["replayed"] is False
    assert retried == {**first["value"], "changed": [], "changed_truncated": False, "replayed": True}
    assert _row(aid)["revision"] == 2 and _changes(aid) == 1


def test_a_change_larger_than_the_log_budget_keeps_its_row_and_receipt(env, monkeypatch):
    """Atomicity (R4, R27): trimming the change log never deletes the receipt it has just written."""
    from src.artifacts.sheets import drafts

    aid = _create(env)
    monkeypatch.setattr(drafts, "MAX_LOG_BYTES", 1)
    draft = _draft(env, aid).json()
    assert _apply(env, aid, A1, "big", draft=draft).status_code == 200
    assert _changes(aid) == 1
    again = _apply(env, aid, A1, "big", draft=draft)
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert _row(aid)["revision"] == 2


def test_turning_the_switch_off_while_a_sheet_is_created_leaves_nothing_behind(env, flags, monkeypatch, store):
    """Switch toggled mid-operation (R6): the creation callback re-checks under the artifact lock and cleans up."""
    objects = set(store.objects)
    _after_engine(monkeypatch, "render", lambda: flags.update(artifact_sheets=False))
    refused = env["c"].post("/api/artifacts/sheets", data={"title": "Created late"}, headers=env["owner"])
    assert refused.status_code == 404 and refused.json()["detail"]["error"] == "artifact_sheets_disabled"
    assert _one("SELECT count(*) FROM artifacts WHERE title = 'Created late'") == 0
    assert set(store.objects) == objects


def test_a_sheet_purged_while_its_publish_is_prepared_is_a_typed_not_found(env, monkeypatch):
    """Access revoked mid-operation (R7): a purge before the version number is allocated is a typed 404."""
    from src.artifacts.service import ArtifactsService, service

    aid = _create(env)
    assert _apply(env, aid, A1, "m1").status_code == 200
    draft = _draft(env, aid).json()
    real = ArtifactsService._check_retention

    def purge_first(self, artifact_id, state):
        service().trash(actor=OWNER, artifact_id=artifact_id)
        service().purge(actor=OWNER, artifact_id=artifact_id)
        return real(self, artifact_id, state)

    monkeypatch.setattr(ArtifactsService, "_check_retention", purge_first)
    with pytest.raises(NotFound):
        _drafts().publish(OWNER, aid, expected_revision=draft["revision"], generation=draft["generation"])
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a", a=aid) == 0


def test_actor_ids_in_the_body_are_ignored(env):
    """Security (R8): the change is stamped with the authenticated caller."""
    aid = _create(env)
    written = _apply(env, aid, A1, "m-ids", actor_user_id="other1", user_id="other1", agent_id="agent-x")
    assert written.status_code == 200, written.text
    change = _sql(
        "SELECT actor_user_id, actor_agent_id FROM artifact_sheet_draft_changes WHERE artifact_id = :a", a=aid
    )
    assert change == [{"actor_user_id": "analyst1", "actor_agent_id": None}]
    assert (_row(aid)["updated_by_user_id"], _row(aid)["updated_by_agent_id"]) == ("analyst1", None)


def test_engine_version_skew_is_refused_and_a_new_engine_migrates_the_draft_on_its_next_write(env, monkeypatch):
    """Non-obvious logic (R14): diffs never cross engine versions; a write migrates and starts a new generation."""
    aid = _create(env)
    draft = _draft(env, aid).json()
    skewed = env["c"].post(
        f"/api/artifacts/{aid}/sheet/apply",
        json={
            "base_revision": draft["revision"],
            "generation": draft["generation"],
            "mutation_id": "skew",
            "diffs": base64.b64encode(b"\x01\x02").decode(),
            "engine_version": "0.0.1",
        },
        headers=env["owner"],
    )
    assert skewed.status_code == 409 and skewed.json()["detail"]["error"] == "engine_version_mismatch"
    assert _apply(env, aid, A1, "before-upgrade", draft=draft).status_code == 200
    assert _changes(aid) == 1

    monkeypatch.setattr(engine, "ENGINE_VERSION", "9.9.9")
    served = _draft(env, aid).json()
    assert served["engine_version"] == "9.9.9" and served["generation"] == draft["generation"]
    assert _row(aid)["engine_version"] != "9.9.9" and _changes(aid) == 1
    moved = _apply(env, aid, A1, "after-upgrade", draft=served)
    assert moved.status_code == 409 and moved.json()["detail"]["error"] == "stale_revision"
    migrated = _row(aid)
    assert migrated["engine_version"] == "9.9.9" and migrated["generation"] == draft["generation"] + 1
    assert _changes(aid) == 0


def test_a_server_older_than_the_draft_engine_refuses_writes_and_still_serves_reads(env, monkeypatch):
    """Non-obvious logic (R14): engines only move forward; an older server reads from an in-memory rebuild."""
    aid = _create(env)
    before = _row(aid)
    monkeypatch.setattr(engine, "ENGINE_VERSION", "0.0.1")
    draft = _draft(env, aid)
    assert draft.status_code == 200 and draft.json()["engine_version"] == "0.0.1"
    read = env["c"].get(f"/api/artifacts/{aid}/sheet/range", params={"range": "A1:B2"}, headers=env["owner"])
    assert read.status_code == 200, read.text
    workbook = env["c"].get(f"/api/artifacts/{aid}/sheet/workbook", headers=env["owner"])
    assert workbook.status_code == 200 and workbook.headers["x-sheet-engine-version"] == "0.0.1"
    refused = _apply(env, aid, A1, "behind", draft=draft.json())
    assert refused.status_code == 503 and refused.json()["detail"]["error"] == "sheet_engine_behind"
    with pytest.raises(SheetEngineBehind):
        _drafts().publish(OWNER, aid, expected_revision=1, generation=1)
    after = _row(aid)
    assert (after["revision"], after["generation"], after["engine_version"]) == (
        before["revision"],
        before["generation"],
        before["engine_version"],
    )
    assert _changes(aid) == 0 and _live(aid) == 1


def test_a_draft_saved_by_the_unpatched_engine_recomputes_its_formulas_when_it_moves_forward(env, store, monkeypatch):
    """A bug that was found: a migration kept the formula values the older engine had cached in the stored workbook."""
    aid = _create(env)
    cells = [{"sheet": 0, "cell": "A1", "input": "2"}, {"sheet": 0, "cell": "B1", "input": "=A1*4321"}]
    assert _apply(env, aid, cells, "formula").status_code == 200
    stale = _with_cached_value(bytes(_row(aid)["workbook_xlsx"]), "B1", "1357913")
    _sql(
        "UPDATE artifact_sheet_drafts SET workbook_xlsx = :x, engine_version = '0.9.1' WHERE artifact_id = :a",
        x=stale,
        a=aid,
    )
    monkeypatch.setattr(engine, "ENGINE_VERSION", "0.9.1-agnes.1")
    xlsx = env["c"].get(f"/api/artifacts/{aid}/sheet/workbook", params={"format": "xlsx"}, headers=env["owner"])
    assert xlsx.status_code == 200 and xlsx.headers["x-sheet-engine-version"] == "0.9.1-agnes.1"
    assert _cached_value(xlsx.content, "B1") == "8642"
    read = env["c"].get(f"/api/artifacts/{aid}/sheet/range", params={"range": "B1"}, headers=env["owner"])
    assert read.status_code == 200, read.text
    assert read.json()["rows"][0][0]["formatted"] == "8642"
    loaded = env["c"].get(f"/api/artifacts/{aid}/sheet/workbook", params={"format": "native"}, headers=env["owner"])
    assert loaded.status_code == 200 and loaded.headers["x-sheet-engine-version"] == "0.9.1-agnes.1"
    published = _publish(env, aid)
    assert published.status_code == 200, published.text
    html = store.objects[_one("SELECT html_key FROM artifact_versions WHERE artifact_id = :a AND number = 2", a=aid)]
    assert b"8642" in html and b"1357913" not in html


def test_a_restore_recomputes_the_published_workbook_and_a_same_engine_read_keeps_its_values(env, store):
    """Non-obvious logic (R14): restore recomputes a published workbook; reads of a same-engine draft never do."""
    aid = _create(env)
    cells = [
        {"sheet": 0, "cell": "A1", "input": "2"},
        {"sheet": 0, "cell": "B1", "input": "=A1*4321"},
        {"sheet": 0, "cell": "C1", "input": "=RAND()"},
    ]
    assert _apply(env, aid, cells, "formula").status_code == 200

    def row() -> list[str]:
        read = env["c"].get(f"/api/artifacts/{aid}/sheet/range", params={"range": "B1:C1"}, headers=env["owner"])
        assert read.status_code == 200, read.text
        return [cell["formatted"] for cell in read.json()["rows"][0]]

    first = row()
    assert row() == first and first[0] == "8642"
    assert _publish(env, aid).status_code == 200
    key = _one("SELECT workbook_key FROM artifact_versions WHERE artifact_id = :a AND number = 2", a=aid)
    store.objects[key] = _with_cached_value(store.objects[key], "B1", "1357913")
    draft = _draft(env, aid).json()
    restored = env["c"].post(
        f"/api/artifacts/{aid}/sheet/reset",
        json={"to_version": 2, "expected_revision": draft["revision"], "generation": draft["generation"]},
        headers=env["owner"],
    )
    assert restored.status_code == 200, restored.text
    assert row()[0] == "8642"


def test_a_migration_that_loses_its_compare_and_set_never_dispatches_across_engines(env, monkeypatch):
    """Concurrency (R14): another write lands during the rebuild; the write is refused, never sent to the engine."""
    aid = _create(env)
    _sql("UPDATE artifact_sheet_drafts SET engine_version = '0.0.1' WHERE artifact_id = :a", a=aid)
    real_rebuild = engine.rebuild_native
    calls = {"rebuild": 0, "apply": 0}

    def racing_rebuild(xlsx, limits):
        result = real_rebuild(xlsx, limits)
        calls["rebuild"] += 1
        if calls["rebuild"] == 1:
            _sql("UPDATE artifact_sheet_drafts SET revision = revision + 1 WHERE artifact_id = :a", a=aid)
        return result

    monkeypatch.setattr(engine, "rebuild_native", racing_rebuild)
    _after_engine(monkeypatch, "apply_cells", lambda: calls.update(apply=calls["apply"] + 1))
    with pytest.raises(ArtifactError) as refused:
        _service_apply(aid, "cross", revision=2, generation=1)
    assert refused.value.code == "stale_revision"
    assert calls["apply"] == 0
    row = _row(aid)
    assert row["engine_version"] == engine.ENGINE_VERSION and row["generation"] == 2


def test_the_editor_load_moves_a_writable_draft_to_the_newer_engine(env):
    """Non-obvious logic (R14): the editor's workbook load migrates a writable draft, so its first edit is not stale."""
    aid = _create(env)
    _sql("UPDATE artifact_sheet_drafts SET engine_version = '0.0.1' WHERE artifact_id = :a", a=aid)
    got = env["c"].get(f"/api/artifacts/{aid}/sheet/workbook", params={"format": "native"}, headers=env["owner"])
    assert got.status_code == 200, got.text
    assert got.headers["x-sheet-engine-version"] == engine.ENGINE_VERSION
    assert got.headers["x-sheet-generation"] == "2"
    row = _row(aid)
    assert (row["engine_version"], row["generation"]) == (engine.ENGINE_VERSION, 2)
    assert bytes(row["workbook_native"]) == got.content
    loaded = {"revision": int(got.headers["x-sheet-revision"]), "generation": 2}
    written = _apply(env, aid, A1, "after-load", draft=loaded)
    assert written.status_code == 200, written.text


def test_an_edit_right_revoked_while_the_editor_load_migrates_refuses_the_load(env, monkeypatch):
    """Access revoked mid-operation (R7, R17): a refused migration never falls back to serving the draft."""
    from src.artifacts.content_access import ArtifactContentAccess
    from src.artifacts.service import service

    aid = _create(env)
    _sql("UPDATE artifact_sheet_drafts SET engine_version = '0.0.1' WHERE artifact_id = :a", a=aid)
    mover = _agent("sheet-mover", frozenset({aid}))
    ArtifactContentAccess(service()).grant(actor=OWNER, artifact_id=aid, agent_id="sheet-mover")
    revoked: list[bool] = []

    def revoke() -> None:
        if not revoked:
            revoked.append(True)
            ArtifactContentAccess(service()).revoke(actor=OWNER, artifact_id=aid, agent_id="sheet-mover")

    _after_engine(monkeypatch, "rebuild_native", revoke)
    _as(env, mover)
    try:
        got = env["c"].get(f"/api/artifacts/{aid}/sheet/workbook", params={"format": "native"})
    finally:
        _clear(env)
    assert revoked and got.status_code == 403, got.text
    assert _row(aid)["engine_version"] == "0.0.1"


def test_the_xlsx_download_of_an_older_engine_draft_needs_no_engine(env, monkeypatch):
    """Non-obvious logic (R14): the stored xlsx is served as it is, even when the engine cannot run."""
    aid = _create(env)
    _sql("UPDATE artifact_sheet_drafts SET engine_version = '0.0.1' WHERE artifact_id = :a", a=aid)

    def busy(*_args, **_kwargs):
        raise SheetEngineBusy("The sheet engine is busy; try again in a moment.")

    monkeypatch.setattr(engine, "rebuild_native", busy)
    got = env["c"].get(f"/api/artifacts/{aid}/sheet/workbook", params={"format": "xlsx"}, headers=env["owner"])
    assert got.status_code == 200, got.text
    row = _row(aid)
    assert got.content == bytes(row["workbook_xlsx"]) and row["engine_version"] == "0.0.1"


def test_reads_of_a_final_sheet_whose_draft_has_another_engine_answer_without_writing(env, flags):
    """Non-obvious logic (R14, R18): a read rebuilds in memory and never migrates or seeds a frozen Sheet."""
    aid = _create(env)
    second = _create(env)
    flags["artifact_settings_redesign"] = False
    _sql("UPDATE artifact_sheet_drafts SET engine_version = '0.0.1' WHERE artifact_id = :a", a=aid)
    _sql("UPDATE artifacts SET status = 'final' WHERE id IN (:a, :b)", a=aid, b=second)
    _sql("DELETE FROM artifact_sheet_drafts WHERE artifact_id = :a", a=second)
    before = _row(aid)
    for path, params in (("", {}), ("/workbook", {"format": "native"}), ("/range", {"range": "A1:B2"})):
        got = env["c"].get(f"/api/artifacts/{aid}/sheet{path}", params=params, headers=env["owner"])
        assert got.status_code == 200, (path, got.text)
    after = _row(aid)
    assert (after["engine_version"], after["generation"]) == (before["engine_version"], before["generation"])
    missing = env["c"].get(f"/api/artifacts/{second}/sheet", headers=env["owner"])
    assert missing.status_code == 404 and missing.json()["detail"]["error"] == "no_draft"
    assert _row(second) is None


def test_agents_edit_and_publish_only_under_the_content_edit_authority(env, monkeypatch):
    """Security (R17): read-only agent refused, creator and grant holder write, grant-only cannot reset."""
    from src.artifacts.content_access import ArtifactContentAccess
    from src.artifacts.service import service

    aid = _create(env)
    draft = _draft(env, aid).json()
    reader = _agent("sheet-reader", frozenset({aid}))
    _as(env, reader)
    try:
        assert {r.status_code for r in _draft_routes(env, aid, draft)} == {403}
    finally:
        _clear(env)

    ArtifactContentAccess(service()).grant(actor=OWNER, artifact_id=aid, agent_id="sheet-reader")
    _as(env, reader)
    try:
        assert _apply(env, aid, A1, "agent-1", draft=draft).status_code == 200
        assert _publish(env, aid).status_code == 200
        current = _draft(env, aid).json()
        reset = env["c"].post(
            f"/api/artifacts/{aid}/sheet/reset",
            json={"to_version": 1, "expected_revision": current["revision"], "generation": current["generation"]},
        )
        assert reset.status_code == 403
    finally:
        _clear(env)

    actor = {"id": "analyst1", "agent_id": "sheet-reader", "principal": reader}
    real_apply = engine.apply_cells
    _after_engine(
        monkeypatch,
        "apply_cells",
        lambda: ArtifactContentAccess(service()).revoke(actor=OWNER, artifact_id=aid, agent_id="sheet-reader"),
    )
    revision = _row(aid)["revision"]
    with pytest.raises(InsufficientLevel):
        _service_apply(aid, "agent-2", actor=actor, revision=revision)
    assert _row(aid)["revision"] == revision and _changes(aid) == 1
    monkeypatch.setattr(engine, "apply_cells", real_apply)

    creator = _agent("sheet-creator")
    _as(env, creator)
    try:
        made = env["c"].post("/api/artifacts/sheets", data={"title": "Agent sheet"})
        assert made.status_code == 201, made.text
        own = made.json()["artifact"]["id"]
        assert _apply(env, own, A1, "creator-1").status_code == 200
        assert _publish(env, own).status_code == 200
    finally:
        _clear(env)


def test_a_reset_during_a_publish_wins_and_the_old_publish_is_refused(env, monkeypatch):
    """Concurrency (R19): the finalization checks the generation it published."""
    from src.artifacts.service import ArtifactsService

    aid = _create(env)
    assert _apply(env, aid, A1, "m1").status_code == 200
    draft = _draft(env, aid).json()
    entered, release = threading.Event(), threading.Event()
    real = ArtifactsService._upload_version_blobs

    def gated(self, **kwargs):
        if kwargs.get("workbook_key", "") and kwargs["workbook_key"].endswith("/v2/workbook.xlsx"):
            entered.set()
            assert release.wait(60)
        return real(self, **kwargs)

    monkeypatch.setattr(ArtifactsService, "_upload_version_blobs", gated)
    outcome: dict = {}

    def publish() -> None:
        try:
            outcome["value"] = _drafts().publish(
                OWNER, aid, expected_revision=draft["revision"], generation=draft["generation"]
            )
        except ArtifactError as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=publish)
    worker.start()
    try:
        assert entered.wait(60)
        reset = _drafts().reset(
            OWNER, aid, to_version=1, expected_revision=draft["revision"], generation=draft["generation"]
        )
    finally:
        release.set()
        worker.join(120)

    assert outcome["error"].code == "stale_revision", outcome
    row = _row(aid)
    assert row["generation"] == reset["generation"] == draft["generation"] + 1
    assert row["base_version"] == 1 and row["published_version"] is None
    assert _live(aid) == 1
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'reserved'", a=aid) == 0


def test_two_publishes_of_one_generation_racing_both_succeed(env, monkeypatch):
    """Concurrency (R19): a publish whose base another publish of the same draft advanced retries on that base."""
    aid = _create(env)
    assert _apply(env, aid, A1, "m1").status_code == 200
    entered, release = threading.Event(), threading.Event()
    real = engine.render
    calls = {"n": 0}
    first: dict = {}

    def gated(native, title, limits):
        result = real(native, title, limits)
        calls["n"] += 1
        if calls["n"] == 1:
            entered.set()
            assert release.wait(60)
        elif calls["n"] == 2:
            release.set()
            worker.join(120)
        return result

    def publish_older() -> None:
        try:
            first["value"] = _drafts().publish(OWNER, aid, expected_revision=2, generation=1)
        except ArtifactError as exc:
            first["error"] = exc

    monkeypatch.setattr(engine, "render", gated)
    worker = threading.Thread(target=publish_older)
    worker.start()
    try:
        assert entered.wait(60)
        _service_apply(aid, "m2", cells=[{"sheet": 0, "cell": "A1", "input": "5"}], revision=2)
        second = _drafts().publish(OWNER, aid, expected_revision=3, generation=1)
    finally:
        release.set()
        worker.join(120)
    assert first["value"]["version"] == 2, first
    assert second["version"] == 3
    row = _row(aid)
    assert (row["base_version"], row["published_revision"], row["published_version"]) == (3, 3, 3)


def test_a_publish_overtaken_while_it_classifies_its_refusal_never_asks_for_a_needless_rebase(env, monkeypatch):
    """Concurrency (R19): the draft base and the latest version are judged from one snapshot."""
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifact_sheet_drafts_pg import ArtifactSheetDraftsPgRepository

    aid = _create(env)
    assert _apply(env, aid, A1, "m1").status_code == 200
    entered, release = threading.Event(), threading.Event()
    armed = {"on": False}
    first: dict = {}
    real_upload, real_render = ArtifactsService._upload_version_blobs, engine.render

    def gated_upload(self, **kwargs):
        if kwargs.get("workbook_key", "").endswith("/v2/workbook.xlsx") and not release.is_set():
            entered.set()
            assert release.wait(60)
        return real_upload(self, **kwargs)

    def arming_render(*args, **kwargs):
        result = real_render(*args, **kwargs)
        if threading.current_thread() is not worker:
            armed["on"] = True
        return result

    def finish_first_after(read):
        def wrapped(self, *args, **kwargs):
            result = read(self, *args, **kwargs)
            if armed["on"]:
                armed["on"] = False
                release.set()
                worker.join(120)
            return result

        return wrapped

    def publish_older() -> None:
        try:
            first["value"] = _drafts().publish(OWNER, aid, expected_revision=2, generation=1)
        except ArtifactError as exc:
            first["error"] = exc

    monkeypatch.setattr(ArtifactsService, "_upload_version_blobs", gated_upload)
    monkeypatch.setattr(engine, "render", arming_render)
    for name in ("get", "publish_state"):
        read = getattr(ArtifactSheetDraftsPgRepository, name, None)
        if read is not None:
            monkeypatch.setattr(ArtifactSheetDraftsPgRepository, name, finish_first_after(read))
    worker = threading.Thread(target=publish_older)
    worker.start()
    try:
        assert entered.wait(60)
        _service_apply(aid, "m2", cells=[{"sheet": 0, "cell": "A1", "input": "5"}], revision=2)
        with pytest.raises(ArtifactError) as raced:
            _drafts().publish(OWNER, aid, expected_revision=3, generation=1)
    finally:
        release.set()
        worker.join(120)
    assert raced.value.code == "publish_in_progress", raced.value.code
    assert first["value"]["version"] == 2, first


def test_publishing_after_the_base_version_was_deleted_asks_for_a_rebase(env):
    """Non-obvious logic (R21): a base that is no longer a live version answers base_not_head, never 404."""
    from src.artifacts.service import service

    aid = _create(env)
    assert _apply(env, aid, A1, "m1").status_code == 200
    assert _publish(env, aid).json()["version"] == 2
    assert _apply(env, aid, [{"sheet": 0, "cell": "A1", "input": "3"}], "m2").status_code == 200
    assert _publish(env, aid).json()["version"] == 3
    service().set_head(actor=OWNER, artifact_id=aid, mode="pinned", number=2)
    service().delete_live_version(actor=OWNER, artifact_id=aid, number=3)
    refused = _publish(env, aid)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"] == "base_not_head" and refused.json()["detail"]["latest_version"] == 2
    current = _draft(env, aid).json()
    rebased = env["c"].post(
        f"/api/artifacts/{aid}/sheet/rebase",
        json={"expected_revision": current["revision"], "generation": current["generation"]},
        headers=env["owner"],
    )
    assert rebased.status_code == 200 and rebased.json()["base_version"] == 2
    published = _publish(env, aid)
    assert published.status_code == 200, published.text
    assert published.json()["version"] == 4


def test_the_workbook_headers_and_change_polls_are_one_snapshot(env, monkeypatch):
    """Non-obvious logic (R20): bytes and revision from one row; reload when the log cannot bridge the gap."""
    from src.artifacts.sheets import drafts

    aid = _create(env)
    assert _apply(env, aid, A1, "m1").status_code == 200
    got = env["c"].get(f"/api/artifacts/{aid}/sheet/workbook", params={"format": "native"}, headers=env["owner"])
    row = _row(aid)
    assert got.content == bytes(row["workbook_native"])
    assert (got.headers["x-sheet-revision"], got.headers["x-sheet-generation"]) == ("2", "1")
    assert got.headers["x-sheet-engine-version"] == row["engine_version"]
    assert got.headers["cache-control"] == "no-store"

    def poll(since: int, generation: int = 1) -> dict:
        r = env["c"].get(
            f"/api/artifacts/{aid}/sheet/changes",
            params={"since": since, "generation": generation},
            headers=env["owner"],
        )
        assert r.status_code == 200, r.text
        return r.json()

    fresh = poll(1)
    assert (fresh["from_revision"], fresh["to_revision"], fresh["reload"], len(fresh["diffs"])) == (1, 2, False, 1)

    monkeypatch.setattr(drafts, "MAX_LOG_ROWS", 1)
    assert _apply(env, aid, [{"sheet": 0, "cell": "A2", "input": "3"}], "m2").status_code == 200
    assert _apply(env, aid, [{"sheet": 0, "cell": "A3", "input": "4"}], "m3").status_code == 200
    trimmed = poll(1)
    assert trimmed["reload"] is True and trimmed["diffs"] == []
    assert poll(3)["diffs"] and poll(3)["reload"] is False

    current = _draft(env, aid).json()
    reset = env["c"].post(
        f"/api/artifacts/{aid}/sheet/reset",
        json={"to_version": 1, "expected_revision": current["revision"], "generation": current["generation"]},
        headers=env["owner"],
    )
    assert reset.status_code == 200, reset.text
    assert poll(current["revision"], current["generation"])["reload"] is True


def test_a_publish_with_an_older_version_pinned_is_based_on_the_latest_live_version(env):
    """Non-obvious logic (R21): the base is the latest live version, not the pinned head."""
    from src.artifacts.service import service

    aid = _create(env)
    assert _apply(env, aid, A1, "m1").status_code == 200
    assert _publish(env, aid).json()["version"] == 2
    service().set_head(actor=OWNER, artifact_id=aid, mode="pinned", number=1)
    assert _apply(env, aid, [{"sheet": 0, "cell": "A1", "input": "5"}], "m2").status_code == 200
    published = _publish(env, aid)
    assert published.status_code == 200, published.text
    assert published.json()["version"] == 3 and published.json()["reader_visible"] is False
    assert _draft(env, aid).json()["base_version"] == 3


def test_a_sheet_is_created_private_and_only_by_people_and_agents(env):
    """Security (R22): no visibility-widening field, restricted non-agent principals refused."""
    aid = _create(env)
    artifact = _sql("SELECT visibility, instance_audience FROM artifacts WHERE id = :a", a=aid)[0]
    assert artifact == {"visibility": "instance", "instance_audience": "shared"}
    widened = env["c"].post(
        "/api/artifacts/sheets", data={"title": "Open", "visibility": "public"}, headers=env["owner"]
    )
    assert widened.status_code == 422
    viewer = DataAppViewerPrincipal(
        slug="app",
        app_id="app-1",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        viewer_user_id="analyst1",
        viewer_email="analyst@test.com",
        intersection={},
    )
    _as(env, viewer)
    try:
        refused = env["c"].post("/api/artifacts/sheets", data={"title": "Shared"})
        assert refused.status_code == 403 and refused.json()["detail"]["error"] == "principal_not_supported"
    finally:
        _clear(env)


def test_with_the_switch_off_drafts_stay_readable_and_nothing_changes(env, flags):
    """Switch off (R23): every mutation 404, existing drafts readable, no draft is started."""
    aid = _create(env)
    second = _create(env)
    draft = _draft(env, aid).json()
    flags["artifact_sheets"] = False
    env["c"].headers.update(env["owner"])
    try:
        responses = _draft_routes(env, aid, draft)
        assert [r.status_code for r in responses[:4]] == [200, 200, 200, 200]
        assert {r.json()["detail"]["error"] for r in responses[4:]} == {"artifact_sheets_disabled"}
        created = env["c"].post("/api/artifacts/sheets", data={"title": "Off"})
        assert created.status_code == 404 and created.json()["detail"]["error"] == "artifact_sheets_disabled"
        _sql("DELETE FROM artifact_sheet_drafts WHERE artifact_id = :a", a=second)
        missing = env["c"].get(f"/api/artifacts/{second}/sheet")
        assert missing.status_code == 404 and missing.json()["detail"]["error"] == "no_draft"
    finally:
        env["c"].headers.pop("Authorization", None)
    assert _row(second) is None and _row(aid)["revision"] == 1


def test_purging_a_sheet_removes_its_draft_and_change_log(env):
    """Lifecycle (R18, R27): the draft rows go with the artifact."""
    from src.artifacts.service import service

    aid = _create(env)
    assert _apply(env, aid, A1, "m1").status_code == 200
    service().trash(actor=OWNER, artifact_id=aid)
    service().purge(actor=OWNER, artifact_id=aid)
    assert _row(aid) is None and _changes(aid) == 0
