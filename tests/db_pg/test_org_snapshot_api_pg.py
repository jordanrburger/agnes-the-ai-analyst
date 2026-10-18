from __future__ import annotations

from app.auth.jwt import create_access_token

from ._parity_sweep_util import build_seeded_client


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _push(client, token, rows, source="brain"):
    return client.post(
        "/api/admin/org-snapshot",
        json={"source": source, "generated_at": "2026-10-18T08:00:00Z", "rows": rows},
        headers=_auth(token),
    )


class TestOrgSnapshotImport:
    def test_push_stores_matched_rows_reports_unmatched_and_replaces_per_source(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)

        r = _push(
            client,
            admin_token,
            [
                {"email": " Analyst@Test.com ", "team": "Data Platform", "tribe": "Engineering", "title": "Analyst"},
                {"email": "nobody@test.com", "team": "Ghosts"},
            ],
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["row_count"], body["matched_count"], body["unmatched_count"]) == (2, 1, 1)
        assert body["unmatched_emails"] == ["nobody@test.com"]

        from src.repositories import org_snapshot_repo

        assert org_snapshot_repo().members_by_user()["analyst1"]["team"] == "Data Platform"

        r = _push(client, admin_token, [{"email": "admin@test.com", "tribe": "Leadership"}])
        assert r.status_code == 200, r.text
        members = org_snapshot_repo().members_by_user()
        assert set(members) == {"admin1"}

        r = client.get("/api/admin/org-snapshot", headers=_auth(admin_token))
        assert r.status_code == 200, r.text
        [snapshot] = r.json()["snapshots"]
        assert (snapshot["source"], snapshot["matched_count"], snapshot["unmatched_count"]) == ("brain", 1, 0)

    def test_a_non_admin_cannot_push(self, tmp_path, monkeypatch, pg_engine):
        client, _ = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        analyst_token = create_access_token("analyst1", "analyst@test.com")

        r = _push(client, analyst_token, [{"email": "analyst@test.com", "team": "Data Platform"}])
        assert r.status_code == 403
