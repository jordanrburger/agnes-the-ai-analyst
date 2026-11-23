from __future__ import annotations

import sqlalchemy as sa
import yaml

from ._parity_sweep_util import build_seeded_client

BASE = "/api/admin/directory/sources"
OLD = "2026-11-01T08:00:00Z"
NEW = "2026-11-10T08:00:00Z"


def _client(tmp_path, monkeypatch, pg_engine):
    from app import instance_config

    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump({"features": {"service_accounts_v2": True, "directory": True}})
    )
    instance_config._instance_config = None
    return client, {"Authorization": f"Bearer {token}"}


def _rows(count: int, unit: str = "Sales") -> list[dict]:
    return [{"email": f"p{i}@example.com", "unit": unit, "title": f"T{i}"} for i in range(count)]


def _plan(client, admin, source="hr", **body):
    return client.post(f"{BASE}/{source}/imports", json={"generated_at": NEW, **body}, headers=admin)


def _apply(client, admin, plan_id, source="hr", accept=(), key=None):
    headers = {**admin, **({"Idempotency-Key": key} if key else {})}
    return client.post(f"{BASE}/{source}/imports/{plan_id}/apply", json={"accept": list(accept)}, headers=headers)


def _held(client, admin, source="hr") -> int | None:
    sources = client.get(BASE, headers=admin).json()["sources"]
    return next((s["row_count"] for s in sources if s["source"] == source), None)


def _job_token(client, admin, scope: str, slug: str) -> dict:
    account = client.post("/api/admin/service-accounts", json={"name": slug, "slug": slug}, headers=admin).json()
    minted = client.post(
        f"/api/admin/service-accounts/{account['id']}/tokens", json={"name": "ci", "scopes": [scope]}, headers=admin
    )
    assert minted.status_code == 201, minted.text
    return {"Authorization": f"Bearer {minted.json()['token']}"}


def test_a_truncated_export_is_refused_then_accepted_then_reverted(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": _rows(65)}, headers=admin).status_code == 200

    refused = client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": _rows(12)}, headers=admin)
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["error"] == "import_guard_not_accepted"
    assert detail["guards"][0]["code"] == "mass_removal"
    assert (detail["guards"][0]["detail"]["would_remove"], detail["guards"][0]["detail"]["current_rows"]) == (53, 65)
    assert _held(client, admin) == 65

    planned = _plan(client, admin, rows=_rows(12))
    assert planned.status_code == 201
    plan = planned.json()
    assert (plan["summary"]["removed"], plan["guards"][0]["accept"]) == (53, "mass_removal")
    blocked = _apply(client, admin, plan["plan_id"])
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["error"] == "import_guard_not_accepted"

    applied = _apply(client, admin, plan["plan_id"], accept=["mass_removal"])
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "applied"
    assert _held(client, admin) == 12

    reverted = client.post(f"{BASE}/hr/imports/{plan['plan_id']}/revert", headers=admin)
    assert reverted.status_code == 201, reverted.text
    assert reverted.json()["summary"]["added"] == 53
    assert _apply(client, admin, reverted.json()["plan_id"]).status_code == 200
    assert _held(client, admin) == 65
    history = client.get(f"{BASE}/hr/imports", headers=admin).json()["data"]
    assert [h["status"] for h in history if h["plan_id"] == plan["plan_id"]] == ["reverted"]


def test_an_older_file_is_refused_until_the_guard_is_accepted(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": _rows(5)}, headers=admin).status_code == 200

    older = {"generated_at": OLD, "rows": _rows(5, "Ops")}
    refused = client.put(f"{BASE}/hr", json=older, headers=admin)
    assert refused.status_code == 409
    assert [g["code"] for g in refused.json()["detail"]["guards"]] == ["older_snapshot"]
    accepted = client.put(f"{BASE}/hr", json={**older, "accept": ["older_snapshot"]}, headers=admin)
    assert accepted.status_code == 200, accepted.text


def test_csv_headers_units_and_the_path_separator_are_read_on_the_server(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    text = "﻿Email,Unit\nann@example.com,Sales/Marketing\n"
    plan = _plan(client, admin, csv=text).json()
    assert _apply(client, admin, plan["plan_id"]).status_code == 200
    added = _plan(
        client,
        admin,
        source="lms",
        csv="email,unit_path\nbob@example.com,R&D > Platform\n",
        unit_path_separator=">",
    )
    assert added.status_code == 201, added.text
    assert _apply(client, admin, added.json()["plan_id"], source="lms").status_code == 200

    from src.repositories import directory_repo

    ann = directory_repo().get("ann@example.com")
    bob = directory_repo().get("bob@example.com")
    assert (ann["unit"], ann["unit_path"]) == ("Sales/Marketing", None)
    assert bob["unit_path"] == ["R&D", "Platform"]
    saved = next(s for s in client.get(BASE, headers=admin).json()["sources"] if s["source"] == "hr")
    assert saved["columns"] == {"email": "email", "unit": "unit"}


def test_the_same_file_twice_is_no_change_and_applying_twice_keeps_the_version(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    first = _plan(client, admin, rows=_rows(3)).json()
    done = _apply(client, admin, first["plan_id"], key="k1").json()
    again = _plan(client, admin, rows=_rows(3)).json()
    assert again["no_change"] is True
    second = _apply(client, admin, again["plan_id"]).json()
    repeat = _apply(client, admin, again["plan_id"]).json()
    assert (
        done["summary"]["result"]["version"]
        == second["summary"]["result"]["version"]
        == (repeat["summary"]["result"]["version"])
    )
    assert _apply(client, admin, first["plan_id"], key="k1").json()["plan_id"] == first["plan_id"]


def test_reverting_an_import_that_added_a_person_departs_them_with_the_grace_period(tmp_path, monkeypatch, pg_engine):
    from src.repositories import directory_repo

    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": _rows(2)}, headers=admin).status_code == 200
    added = _plan(client, admin, rows=_rows(3)).json()
    assert _apply(client, admin, added["plan_id"]).status_code == 200
    undo = client.post(f"{BASE}/hr/imports/{added['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, undo["plan_id"]).status_code == 200
    with pg_engine.connect() as conn:
        marked = conn.execute(
            sa.text(
                "SELECT count(*) FROM directory_source_rows WHERE email = 'p2@example.com' AND removed_at IS NOT NULL"
            )
        ).scalar()
    departed, _more = directory_repo().departed(10)
    assert (marked, _held(client, admin), [d["email"] for d in departed]) == (1, 2, ["p2@example.com"])
    redo = client.post(f"{BASE}/hr/imports/{undo['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, redo["plan_id"]).status_code == 200
    assert (_held(client, admin), directory_repo().departed(10)) == (3, ([], False))


def test_upsert_changes_one_person_and_delete_removes_one_from_one_source(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": _rows(4)}, headers=admin).status_code == 200
    assert client.put(f"{BASE}/lms", json={"generated_at": NEW, "rows": _rows(2)}, headers=admin).status_code == 200

    upsert = _plan(client, admin, mode="upsert", rows=[{"email": "p1@example.com", "title": "Chief"}]).json()
    assert (upsert["summary"]["changed"], upsert["summary"]["removed"], upsert["summary"]["unchanged"]) == (1, 0, 3)
    assert _apply(client, admin, upsert["plan_id"]).status_code == 200
    assert _held(client, admin) == 4

    delete = _plan(client, admin, mode="delete", rows=[{"email": "p0@example.com"}]).json()
    assert delete["summary"]["removed"] == 1
    assert _apply(client, admin, delete["plan_id"]).status_code == 200
    assert (_held(client, admin), _held(client, admin, "lms")) == (3, 2)


def test_the_job_route_needs_the_source_scope_and_leaves_a_job_in_the_history(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    job = _job_token(client, admin, "directory-import:hr", "hr-job")
    body = {"generated_at": NEW, "rows": _rows(3)}

    applied = client.put("/api/directory/sources/hr", json=body, headers=job)
    assert applied.status_code == 200, applied.text
    assert "unmatched_emails" not in applied.json()
    assert client.put("/api/directory/sources/hr", json=body, headers=admin).status_code == 403
    other = _job_token(client, admin, "directory-import:lms", "lms-job")
    assert client.put("/api/directory/sources/hr", json=body, headers=other).status_code in (401, 403)

    history = client.get(f"{BASE}/hr/imports", headers=admin).json()["data"]
    assert [(h["channel"], h["status"]) for h in history] == [("job", "applied")]


def test_the_job_token_also_replaces_its_source_absences_and_answers_with_counts(tmp_path, monkeypatch, pg_engine):
    from src.directory.absences import today

    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    job = _job_token(client, admin, "directory-import:hr", "hr-job")
    assert (
        client.put("/api/directory/sources/hr", json={"generated_at": NEW, "rows": _rows(2)}, headers=job).status_code
        == 200
    )
    day = today().isoformat()
    body = {
        "rows": [
            {"email": "p0@example.com", "start_date": day, "end_date": day, "reason": "Doctor"},
            {"email": "nobody@example.com", "start_date": day, "end_date": day},
        ]
    }
    done = client.put("/api/directory/sources/hr/absences", json=body, headers=job)
    assert done.status_code == 200, done.text
    assert (done.json()["stored"], done.json()["unmatched"]) == (1, 1)
    assert "unmatched_emails" not in done.json()
    bad = client.put("/api/directory/sources/hr/absences", json={"rows": [{"email": "p0@example.com"}]}, headers=job)
    assert bad.status_code == 422 and bad.json()["detail"][0]["loc"][:2] == ["body", "rows"]
    many = client.put(
        "/api/directory/sources/hr/absences", json={"rows": [{"email": "p0@example.com"}] * 60}, headers=job
    )
    assert many.status_code == 422 and len(many.json()["detail"]) == 50
    url, big = "/api/directory/sources/hr/absences", b'{"rows": [' + b" " * (9 * 1024 * 1024) + b"]}"
    as_json = {**job, "Content-Type": "application/json"}
    assert client.put(url, content=big, headers=as_json).status_code == 413
    assert client.put(url, content=iter([big[: 4 << 20], big[4 << 20 :]]), headers=as_json).status_code == 413
    for media_type in ("text/plain", "application/vnd.api+json"):
        refused = client.put(url, content=b'{"rows": []}', headers={**job, "Content-Type": media_type})
        assert refused.status_code == 415
    assert client.put("/api/directory/sources/hr/absences", json=body, headers=admin).status_code == 403
    other = _job_token(client, admin, "directory-import:lms", "lms-job")
    assert client.put("/api/directory/sources/hr/absences", json=body, headers=other).status_code in (401, 403)
    assert client.put("/api/admin/directory/sources/hr/absences", json=body, headers=job).status_code in (401, 403)


def test_a_removed_source_comes_back_with_its_place_and_the_first_import_reverts_to_no_source(
    tmp_path, monkeypatch, pg_engine
):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    first = _plan(client, admin, rows=_rows(3)).json()
    assert _apply(client, admin, first["plan_id"]).status_code == 200
    assert client.put(f"{BASE}/lms", json={"generated_at": NEW, "rows": _rows(2)}, headers=admin).status_code == 200
    assert client.patch(f"{BASE}/lms", json={"rank": 1}, headers=admin).status_code == 200
    assert client.patch(f"{BASE}/lms", json={"held_empty": ["title"]}, headers=admin).status_code == 200

    removed = client.delete(f"{BASE}/lms", headers=admin).json()
    assert _held(client, admin, "lms") is None
    back = client.post(f"{BASE}/lms/imports/{removed['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, back["plan_id"], source="lms").status_code == 200
    sources = client.get(BASE, headers=admin).json()["sources"]
    assert next(s["held_empty"] for s in sources if s["source"] == "lms") == ["title"]
    sources = client.get(BASE, headers=admin).json()["sources"]
    assert [(s["source"], s["rank"], s["row_count"]) for s in sources if s["kind"] == "import"] == [
        ("lms", 1, 2),
        ("hr", 2, 3),
    ]

    undo = client.post(f"{BASE}/hr/imports/{first['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, undo["plan_id"]).status_code == 200
    assert _held(client, admin) is None


def test_a_revert_that_changes_no_row_still_brings_back_the_held_empty_fields(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    row = {"email": "p0@example.com", "unit": "Sales", "title": ""}
    assert client.put(f"{BASE}/hr", json={"generated_at": OLD, "rows": [row]}, headers=admin).status_code == 200
    lms = {"generated_at": OLD, "rows": [{**row, "title": "Engineer"}]}
    assert client.put(f"{BASE}/lms", json=lms, headers=admin).status_code == 200
    changed = _plan(client, admin, rows=[{**row, "unit": "Support"}]).json()
    assert _apply(client, admin, changed["plan_id"]).status_code == 200
    assert _apply(client, admin, _plan(client, admin, rows=[row]).json()["plan_id"]).status_code == 200

    def title():
        return client.get("/api/directory/person?email=p0@example.com", headers=admin).json().get("title")

    assert title() == "Engineer"
    assert client.patch(f"{BASE}/hr", json={"held_empty": ["title"]}, headers=admin).status_code == 200
    assert title() in (None, "")
    undo = client.post(f"{BASE}/hr/imports/{changed['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, undo["plan_id"]).status_code == 200
    sources = client.get(BASE, headers=admin).json()["sources"]
    assert next(s["held_empty"] for s in sources if s["source"] == "hr") == []
    assert title() == "Engineer"


def test_a_no_change_import_refreshes_the_source_and_an_old_plan_dies_with_a_removed_source(
    tmp_path, monkeypatch, pg_engine
):
    import sqlalchemy as sa

    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert client.put(f"{BASE}/hr", json={"generated_at": OLD, "rows": _rows(3)}, headers=admin).status_code == 200

    def header():
        with pg_engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT imported_at, generated_at, version FROM org_sources WHERE source = 'hr'")
            ).one()

    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE org_sources SET imported_at = now() - interval '3 days' WHERE source = 'hr'"))
    stale = header()
    same = _plan(client, admin, rows=_rows(3))
    assert same.json()["no_change"] is True
    assert _apply(client, admin, same.json()["plan_id"]).status_code == 200
    fresh = header()
    assert fresh.imported_at > stale.imported_at
    assert fresh.generated_at > stale.generated_at
    assert fresh.version == stale.version

    old = _plan(client, admin, rows=_rows(3, unit="Ops"))
    assert client.delete(f"{BASE}/hr", headers=admin).status_code == 200
    assert (
        client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": _rows(3, unit="Legal")}, headers=admin).status_code
        == 200
    )
    late = _apply(client, admin, old.json()["plan_id"])
    assert (late.status_code, late.json()["detail"]["error"]) == (409, "import_plan_stale")


def test_a_removed_source_is_listed_with_its_removal_until_it_is_reverted(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": _rows(3)}, headers=admin).status_code == 200
    removed = client.delete(f"{BASE}/hr", headers=admin).json()
    listed = client.get(BASE, headers=admin).json()
    assert [(r["source"], r["plan_id"]) for r in listed["removed"]] == [("hr", removed["plan_id"])]
    undo = client.post(f"{BASE}/hr/imports/{removed['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, undo["plan_id"]).status_code == 200
    assert client.get(BASE, headers=admin).json()["removed"] == []

    assert client.put(f"{BASE}/idle", json={"generated_at": NEW, "rows": _rows(2)}, headers=admin).status_code == 200
    emptied = client.put(f"{BASE}/idle", json={"generated_at": NEW, "mode": "delete", "rows": _rows(2)}, headers=admin)
    assert emptied.status_code == 200, emptied.text
    assert _held(client, admin, "idle") == 0
    gone = client.delete(f"{BASE}/idle", headers=admin)
    assert (gone.status_code, gone.json()["removed_count"]) == (200, 0)
    assert _held(client, admin, "idle") is None
    listed = client.get(BASE, headers=admin).json()["removed"]
    assert [(r["source"], r["plan_id"]) for r in listed] == [("idle", gone.json()["plan_id"])]
    history = client.get(f"{BASE}/idle/imports", headers=admin).json()["data"]
    assert [h["plan_id"] for h in history if h["revertable"]] == [gone.json()["plan_id"]]
    back = client.post(f"{BASE}/idle/imports/{gone.json()['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, back["plan_id"], source="idle").status_code == 200
    assert _held(client, admin, "idle") == 0


def test_history_folds_no_change_imports_and_only_a_removal_is_revertable_once_the_source_is_gone(
    tmp_path, monkeypatch, pg_engine
):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    first = _plan(client, admin, rows=_rows(3))
    assert first.json()["summary"]["changes_without_account"] == 3
    assert _apply(client, admin, first.json()["plan_id"]).status_code == 200
    second = _plan(client, admin, rows=_rows(3, unit="Ops")[:2])
    assert second.json()["summary"]["changes_without_account"] == 2
    listed = client.get(f"{BASE}/hr/imports/{second.json()['plan_id']}?kind=without_account", headers=admin).json()
    assert sorted(c["kind"] for c in listed["changes"]) == ["changed", "changed"]
    assert _apply(client, admin, second.json()["plan_id"], accept=["mass_removal"]).status_code == 200

    for _ in range(3):
        same = _plan(client, admin, rows=_rows(3, unit="Ops")[:2])
        assert same.json()["no_change"] is True
        assert _apply(client, admin, same.json()["plan_id"]).status_code == 200

    history = client.get(f"{BASE}/hr/imports", headers=admin).json()["data"]
    quiet = [h for h in history if h["summary"]["no_change"]]
    assert len(quiet) == 1 and quiet[0]["revertable"] is False
    assert len(history) == 3
    undo = client.post(f"{BASE}/hr/imports/{second.json()['plan_id']}/revert", headers=admin)
    again = client.post(f"{BASE}/hr/imports/{second.json()['plan_id']}/revert", headers=admin)
    assert undo.json()["plan_id"] == again.json()["plan_id"]

    removed = client.delete(f"{BASE}/hr", headers=admin).json()
    history = client.get(f"{BASE}/hr/imports", headers=admin).json()["data"]
    assert [h["plan_id"] for h in history if h["revertable"]] == [removed["plan_id"]]
    refused = client.post(f"{BASE}/hr/imports/{second.json()['plan_id']}/revert", headers=admin)
    assert (refused.status_code, refused.json()["detail"]["error"]) == (409, "import_not_revertable")


def test_an_open_revert_plan_is_reused_only_while_the_source_is_unchanged(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert _apply(client, admin, _plan(client, admin, rows=_rows(3)).json()["plan_id"]).status_code == 200
    second = _plan(client, admin, rows=_rows(3, unit="Ops")).json()["plan_id"]
    assert _apply(client, admin, second).status_code == 200
    first_try = client.post(f"{BASE}/hr/imports/{second}/revert", headers=admin).json()["plan_id"]
    assert client.post(f"{BASE}/hr/imports/{second}/revert", headers=admin).json()["plan_id"] == first_try
    assert client.delete(f"{BASE}/hr", headers=admin).status_code == 200
    for unit in ("Legal", "Finance"):
        assert (
            _apply(client, admin, _plan(client, admin, rows=_rows(3, unit=unit)).json()["plan_id"]).status_code == 200
        )
    again = client.post(f"{BASE}/hr/imports/{second}/revert", headers=admin).json()["plan_id"]
    assert again != first_try


def test_imports_a_revert_discarded_read_superseded_until_the_revert_is_reverted(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    ids = {}
    for name, unit in (("first", "Sales"), ("second", "Ops"), ("third", "Legal"), ("fourth", "Finance")):
        planned = _plan(client, admin, rows=_rows(3, unit=unit))
        assert _apply(client, admin, planned.json()["plan_id"]).status_code == 200
        ids[name] = planned.json()["plan_id"]

    def states():
        data = client.get(f"{BASE}/hr/imports", headers=admin).json()["data"]
        return {h["plan_id"]: (h["status"], h["revertable"], h["superseded_by"]) for h in data}

    revert = client.post(f"{BASE}/hr/imports/{ids['second']}/revert", headers=admin).json()
    assert _apply(client, admin, revert["plan_id"]).status_code == 200
    now = states()
    assert now[ids["first"]] == ("applied", True, None)
    assert now[ids["second"]][0] == "reverted"
    for later in ("third", "fourth"):
        assert now[ids[later]] == ("superseded", False, revert["plan_id"])
    assert now[revert["plan_id"]][:2] == ("applied", True)
    shown = client.get(f"{BASE}/hr/imports/{ids['third']}", headers=admin).json()
    assert (shown["status"], shown["superseded_by"]) == ("superseded", revert["plan_id"])

    refused = client.post(f"{BASE}/hr/imports/{ids['third']}/revert", headers=admin)
    assert (refused.status_code, refused.json()["detail"]["error"]) == (409, "import_not_revertable")
    assert ids["second"] in refused.json()["detail"]["message"]

    undo = client.post(f"{BASE}/hr/imports/{revert['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, undo["plan_id"]).status_code == 200
    back = states()
    for later in ("third", "fourth"):
        assert back[ids[later]] == ("applied", True, None)
    assert back[ids["second"]] == ("applied", True, None)
    assert back[revert["plan_id"]][0] == "reverted"
    shown_second = client.get(f"{BASE}/hr/imports/{ids['second']}", headers=admin).json()
    assert shown_second["status"] == "applied"

    again = client.post(f"{BASE}/hr/imports/{undo['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, again["plan_id"]).status_code == 200
    final = states()
    for later in ("third", "fourth"):
        assert final[ids[later]] == ("superseded", False, again["plan_id"])
    assert final[undo["plan_id"]][0] == "reverted"
    assert client.post(f"{BASE}/hr/imports/{ids['fourth']}/revert", headers=admin).status_code == 409
    assert client.get(f"{BASE}/hr/imports/{ids['fourth']}", headers=admin).json()["status"] == "superseded"

    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM directory_imports WHERE id = :id"), {"id": ids["second"]})
    pruned = states()
    for later in ("third", "fourth"):
        assert pruned[ids[later]] == ("superseded", False, again["plan_id"])


def test_a_settings_change_makes_an_open_plan_stale_and_a_root_unit_correction_is_a_change(
    tmp_path, monkeypatch, pg_engine
):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert client.put(f"{BASE}/hr", json={"generated_at": OLD, "rows": _rows(3)}, headers=admin).status_code == 200
    open_plan = _plan(client, admin, rows=_rows(3, unit="Ops")).json()
    assert client.patch(f"{BASE}/hr", json={"stale_after_hours": 48}, headers=admin).status_code == 200
    stale = _apply(client, admin, open_plan["plan_id"])
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "import_plan_stale")

    explicit = [{"email": f"p{i}@example.com", "unit_path": ["Sales"], "title": f"T{i}"} for i in range(3)]
    corrected = _plan(client, admin, rows=explicit).json()
    assert corrected["no_change"] is False
    assert corrected["summary"]["changed"] == 3


def test_an_import_reads_applied_again_once_its_revert_is_reverted(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    ids = {}
    for name, unit in (("first", "Sales"), ("second", "Ops"), ("third", "Legal"), ("fourth", "Finance")):
        planned = _plan(client, admin, rows=_rows(3, unit=unit))
        assert _apply(client, admin, planned.json()["plan_id"]).status_code == 200
        ids[name] = planned.json()["plan_id"]

    def states():
        data = client.get(f"{BASE}/hr/imports", headers=admin).json()["data"]
        return {h["plan_id"]: (h["status"], h["revertable"], h["superseded_by"]) for h in data}

    revert = client.post(f"{BASE}/hr/imports/{ids['second']}/revert", headers=admin).json()
    assert _apply(client, admin, revert["plan_id"]).status_code == 200
    undo = client.post(f"{BASE}/hr/imports/{revert['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, undo["plan_id"]).status_code == 200

    again = client.post(f"{BASE}/hr/imports/{ids['second']}/revert", headers=admin)
    assert again.status_code in (200, 201)
    assert _apply(client, admin, again.json()["plan_id"]).status_code == 200
    final = states()
    assert final[ids["second"]][0] == "reverted"
    assert final[ids["first"]] == ("applied", True, None)
    for later in ("third", "fourth"):
        assert final[ids[later]] == ("superseded", False, again.json()["plan_id"])

    redo = client.post(f"{BASE}/hr/imports/{again.json()['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, redo["plan_id"]).status_code == 200
    chain = states()
    assert chain[ids["second"]][0] == "applied"
    assert chain[again.json()["plan_id"]][0] == "reverted"

    third = client.post(f"{BASE}/hr/imports/{redo['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, third["plan_id"]).status_code == 200
    longer = states()
    assert longer[ids["second"]][0] == "reverted"
    assert longer[again.json()["plan_id"]][0] == "applied"

    lms = []
    for unit in ("Sales", "Ops", "Legal"):
        planned = _plan(client, admin, source="lms", rows=_rows(3, unit=unit))
        assert _apply(client, admin, planned.json()["plan_id"], source="lms").status_code == 200
        lms.append(planned.json()["plan_id"])
    undo_last = client.post(f"{BASE}/lms/imports/{lms[2]}/revert", headers=admin).json()
    assert _apply(client, admin, undo_last["plan_id"], source="lms").status_code == 200
    redo_last = client.post(f"{BASE}/lms/imports/{undo_last['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, redo_last["plan_id"], source="lms").status_code == 200
    undo_middle = client.post(f"{BASE}/lms/imports/{lms[1]}/revert", headers=admin).json()
    assert _apply(client, admin, undo_middle["plan_id"], source="lms").status_code == 200
    lms_states = {
        h["plan_id"]: (h["status"], h["revertable"], h["superseded_by"])
        for h in client.get(f"{BASE}/lms/imports", headers=admin).json()["data"]
    }
    assert lms_states[lms[2]] == ("superseded", False, undo_middle["plan_id"])

    noop = []
    for unit in ("Sales", "Ops", "Sales"):
        planned = _plan(client, admin, source="noop", rows=_rows(3, unit=unit))
        assert _apply(client, admin, planned.json()["plan_id"], source="noop").status_code == 200
        noop.append(planned.json()["plan_id"])
    nothing = client.post(f"{BASE}/noop/imports/{noop[1]}/revert", headers=admin).json()
    assert _apply(client, admin, nothing["plan_id"], source="noop").status_code == 200
    noop_states = {
        h["plan_id"]: (h["status"], h["revertable"])
        for h in client.get(f"{BASE}/noop/imports", headers=admin).json()["data"]
    }
    assert noop_states[noop[1]] == ("reverted", False)


def test_reverting_a_removal_derives_the_people_at_the_restored_rank(tmp_path, monkeypatch, pg_engine):
    from src.repositories import directory_repo

    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    ann = {"email": "ann@example.com", "title": "Director"}
    assert client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": [ann]}, headers=admin).status_code == 200
    lms = {"generated_at": NEW, "rows": [{**ann, "title": "Analyst"}]}
    assert client.put(f"{BASE}/lms", json=lms, headers=admin).status_code == 200
    assert directory_repo().get("ann@example.com")["title"] == "Director"

    removed = client.delete(f"{BASE}/hr", headers=admin).json()
    assert directory_repo().get("ann@example.com")["title"] == "Analyst"
    back = client.post(f"{BASE}/hr/imports/{removed['plan_id']}/revert", headers=admin).json()
    assert _apply(client, admin, back["plan_id"]).status_code == 200
    assert directory_repo().get("ann@example.com")["title"] == "Director"


def test_a_plan_is_stale_once_a_guard_input_changed(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert client.put(f"{BASE}/hr", json={"generated_at": OLD, "rows": _rows(30)}, headers=admin).status_code == 200

    changed = client.post(
        f"{BASE}/hr/imports", json={"generated_at": "2026-11-02T08:00:00Z", "rows": _rows(30, "Ops")}, headers=admin
    ).json()
    newer = {"generated_at": "2026-11-03T08:00:00Z", "rows": _rows(30)}
    assert client.put(f"{BASE}/hr", json=newer, headers=admin).status_code == 200
    late = _apply(client, admin, changed["plan_id"])
    assert (late.status_code, late.json()["detail"]["error"]) == (409, "import_plan_stale")

    shrink = _plan(client, admin, rows=_rows(15)).json()
    assert [g["code"] for g in shrink["guards"]] == ["mass_removal"]
    assert client.patch(f"{BASE}/hr", json={"mass_removal_threshold": 5}, headers=admin).status_code == 200
    again = _apply(client, admin, shrink["plan_id"], accept=["mass_removal"])
    assert (again.status_code, again.json()["detail"]["error"]) == (409, "import_plan_stale")


def test_an_unchanged_file_still_saves_the_column_map_and_a_naive_timestamp_plans(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    rows = [{"email": "ann@example.com", "unit": "Sales"}]
    assert client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": rows}, headers=admin).status_code == 200

    planned = _plan(
        client, admin, csv="Login,Dept\nann@example.com,Sales\n", columns={"Login": "email", "Dept": "unit"}
    )
    assert planned.json()["no_change"] is True
    assert _apply(client, admin, planned.json()["plan_id"]).status_code == 200
    saved = next(s for s in client.get(BASE, headers=admin).json()["sources"] if s["source"] == "hr")
    assert saved["columns"] == {"login": "email", "dept": "unit"}

    shorthand = client.put(
        f"{BASE}/hr",
        json={
            "generated_at": NEW,
            "csv": "Mail,Dept\nann@example.com,Sales\n",
            "columns": {"Mail": "email", "Dept": "unit"},
        },
        headers=admin,
    )
    assert shorthand.status_code == 200, shorthand.text
    assert shorthand.json()["no_change"] is False

    naive = client.post(f"{BASE}/hr/imports", json={"generated_at": "2026-11-10T08:00:00", "rows": rows}, headers=admin)
    assert naive.status_code == 201, naive.text


def test_the_job_route_keeps_mapped_keys_and_a_dry_run_shows_no_emails(tmp_path, monkeypatch, pg_engine):
    from src.repositories import directory_repo

    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    job = _job_token(client, admin, "directory-import:hr", "hr-job")
    rows = [{"e-mail": "ann@example.com", "department": "Sales", "manager": "boss@example.com"}]
    applied = client.put("/api/directory/sources/hr", json={"generated_at": NEW, "rows": rows}, headers=job)
    assert applied.status_code == 200, applied.text
    assert directory_repo().get("ann@example.com")["unit"] == "Sales"

    dry = client.put("/api/directory/sources/hr", json={"rows": [], "dry_run": True, "accept": []}, headers=job)
    assert dry.status_code == 200, dry.text
    for notice in dry.json()["notices"]:
        assert "emails" not in notice["detail"]


def test_delete_mode_counts_who_stays_and_rows_received_counts_every_row(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": _rows(5)}, headers=admin).status_code == 200
    gone = _plan(client, admin, mode="delete", rows=_rows(1)).json()
    assert (gone["summary"]["removed"], gone["summary"]["unchanged"]) == (1, 4)

    twice = _plan(client, admin, mode="upsert", rows=[*_rows(1), *_rows(1)]).json()
    assert (twice["summary"]["rows_received"], twice["summary"]["duplicates"]) == (2, 1)


def test_a_two_step_refusal_is_recorded_and_the_history_pages_and_searches(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    assert client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": _rows(30)}, headers=admin).status_code == 200
    plan = _plan(client, admin, rows=_rows(5)).json()
    assert _apply(client, admin, plan["plan_id"]).status_code == 409
    seen = client.get(f"{BASE}/hr/imports", headers=admin).json()["data"]
    assert next(h["status"] for h in seen if h["plan_id"] == plan["plan_id"]) == "refused"

    for unit in ("Ops", "Legal", "Finance"):
        assert (
            client.put(f"{BASE}/hr", json={"generated_at": NEW, "rows": _rows(30, unit)}, headers=admin).status_code
            == 200
        )
    first = client.get(f"{BASE}/hr/imports?limit=2", headers=admin).json()
    assert first["has_more"] is True
    rest = client.get(f"{BASE}/hr/imports?limit=2&cursor={first['next_cursor']}", headers=admin).json()
    assert {h["plan_id"] for h in first["data"]}.isdisjoint(h["plan_id"] for h in rest["data"])
    found = client.get(f"{BASE}/hr/imports?q=refused", headers=admin).json()["data"]
    assert [h["plan_id"] for h in found] == [plan["plan_id"]]

    shown = client.get(f"{BASE}/hr/imports/{plan['plan_id']}?q=P2", headers=admin).json()
    assert len(shown["changes"]) == 10 and all("p2" in c["email"] for c in shown["changes"])


def test_a_revert_plan_counts_the_later_imports_it_discards(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    ids = []
    for unit in ("Sales", "Ops", "Legal"):
        planned = _plan(client, admin, rows=_rows(3, unit=unit)).json()
        assert _apply(client, admin, planned["plan_id"]).status_code == 200
        ids.append(planned["plan_id"])
    revert = client.post(f"{BASE}/hr/imports/{ids[0]}/revert", headers=admin)
    assert revert.json()["summary"]["discards"] == 2
    last = client.post(f"{BASE}/hr/imports/{ids[2]}/revert", headers=admin)
    assert last.json()["summary"]["discards"] == 0


def test_an_unchanged_main_import_still_renames_the_people_it_pairs_by_alias(tmp_path, monkeypatch, pg_engine):
    from src.directory.sync import ListedUser
    from src.repositories import directory_repo

    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    directory_repo().apply_listed(
        "sync:okta", [ListedUser(external_id="o1", email="ada@x.com", aliases=("ada.l@x.com",))]
    )
    rows = [{"email": "ada.l@x.com", "title": "Eng"}]
    assert _apply(client, admin, _plan(client, admin, rows=rows).json()["plan_id"]).status_code == 200
    repo = directory_repo()
    repo.set_main_source("hr", plan_id=repo.main_source_plan("hr")["plan_id"])
    assert repo.resolve_person("ada.l@x.com")["primary_email"] == "ada@x.com"
    again = _plan(client, admin, rows=rows).json()
    assert again["no_change"] is True
    assert _apply(client, admin, again["plan_id"]).status_code == 200
    assert directory_repo().resolve_person("ada.l@x.com")["primary_email"] == "ada.l@x.com"
