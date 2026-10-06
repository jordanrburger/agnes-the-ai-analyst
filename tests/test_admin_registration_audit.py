"""#3077: every way an admin puts a table into the registry leaves an audit
row, under the action name the catalog documents.

The incident report could not find who registered the table that took the
sync down: it searched `table.` / `registry.` prefixes, while the REST
registration is audited as `register_table`, and the bulk path
(`/discover-and-register`) declared `table_registry.discover_and_register`
in its audit posture without ever writing it.
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _rows(action: str):
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action=action, limit=20)
    return rows


def test_register_table_is_audited_by_name(seeded_app, monkeypatch):
    monkeypatch.setattr("app.api.admin._verify_keboola_source_table", lambda request: [])
    r = seeded_app["client"].post(
        "/api/admin/register-table",
        json={"name": "audited_t", "source_type": "keboola", "bucket": "in.c-a", "source_table": "t"},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 201, r.text
    assert [row["resource"] for row in _rows("register_table")] == ["audited_t"]


def test_bulk_discover_and_register_is_audited(seeded_app, monkeypatch):
    monkeypatch.setattr(
        "app.api.admin._discover_and_register_tables",
        lambda conn, email, dry_run=False: {
            "registered": 2,
            "skipped": 1,
            "errors": 0,
            "drifted": 0,
            "tables": ["a", "b"],
            "source": "keboola",
            "dry_run": dry_run,
        },
    )
    r = seeded_app["client"].post("/api/admin/discover-and-register", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text

    # Written by the route-posture layer (`src/audit_posture.py`), not by the
    # handler: the row records that the bulk registration ran and who ran it.
    rows = _rows("table_registry.discover_and_register")
    assert len(rows) == 1
    assert rows[0]["user_id"]
