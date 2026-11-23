from __future__ import annotations

from datetime import datetime

import pytest

pytestmark = pytest.mark.pg_only

OLD_LABEL = "11111111-2222-3333-4444-555555555555"
NEW_LABEL = "66666666-7777-8888-9999-000000000000"


def _make_repo(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    import src.db_pg as db_pg
    from src.models.sharepoint_state import SharepointLabelObservation

    db_pg.dispose()
    engine = db_pg.get_engine()
    SharepointLabelObservation.__table__.create(engine, checkfirst=True)

    from src.repositories.sharepoint_label_observations_pg import SharepointLabelObservationsPgRepository

    return SharepointLabelObservationsPgRepository(engine)


def _row(outcome="labelled", label_ids=(OLD_LABEL,), ctag="ctag-1", decision="keep", purged=False, item_id="item1"):
    return {
        "connection_id": "conn1",
        "item_id": item_id,
        "scope_id": "b!drive1",
        "drive_id": "b!drive1",
        "outcome": outcome,
        "label_ids": list(label_ids),
        "http_status": 200,
        "error_code": "",
        "latency_ms": 430,
        "ext": "docx",
        "size_bytes": 1024,
        "ctag": ctag,
        "etag": "etag-1",
        "decision": decision,
        "purged": purged,
    }


def test_a_label_change_records_the_old_and_new_label_with_the_old_and_new_ctag(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)

    repo.record(_row(label_ids=(), outcome="no_label", ctag="ctag-1"))
    first = repo.get("conn1", "item1")
    assert first["reads"] == 1
    assert first["label_changed_at"] is None
    assert first["ctag_moved"] is None

    repo.record(_row(label_ids=(OLD_LABEL,), ctag="ctag-1"))
    unmoved = repo.get("conn1", "item1")
    assert (unmoved["prev_label_ids"], unmoved["prev_ctag"], unmoved["ctag"]) == ([], "ctag-1", "ctag-1")
    assert unmoved["ctag_moved"] is False

    repo.record(_row(label_ids=(NEW_LABEL,), ctag="ctag-2", decision="skip_label", purged=True))
    moved = repo.get("conn1", "item1")
    assert moved["reads"] == 3
    assert (moved["prev_label_ids"], moved["label_ids"]) == ([OLD_LABEL], [NEW_LABEL])
    assert (moved["prev_ctag"], moved["ctag"], moved["ctag_moved"]) == ("ctag-1", "ctag-2", True)
    assert moved["purged_at"] is not None

    repo.record(_row(label_ids=(), outcome="no_label", ctag="ctag-3"))
    regained = repo.get("conn1", "item1")
    assert (regained["decision"], regained["purged_at"]) == ("keep", None)


def test_an_inconclusive_read_keeps_the_last_known_labels_and_is_not_a_change(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.record(_row())

    repo.record(_row(outcome="throttled", label_ids=()))

    current = repo.get("conn1", "item1")
    assert current["outcome"] == "throttled"
    assert current["label_ids"] == [OLD_LABEL]
    assert current["label_changed_at"] is None


def test_a_label_change_across_an_unread_attempt_compares_with_the_last_read_that_worked(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.record(_row(label_ids=(OLD_LABEL,), ctag="ctag-A"))

    repo.record(_row(outcome="throttled", label_ids=(), ctag="ctag-unread", decision="skip_unread"))
    held = repo.get("conn1", "item1")
    assert (held["label_ids"], held["ctag"], held["decision"], held["label_changed_at"]) == (
        [OLD_LABEL],
        "ctag-A",
        "skip_unread",
        None,
    )

    repo.record(_row(label_ids=(NEW_LABEL,), ctag="ctag-B"))
    changed = repo.get("conn1", "item1")
    assert (changed["prev_label_ids"], changed["label_ids"]) == ([OLD_LABEL], [NEW_LABEL])
    assert (changed["prev_ctag"], changed["ctag"], changed["ctag_moved"]) == ("ctag-A", "ctag-B", True)
    assert [i["item_id"] for i in repo.summary("conn1")["label_changes"]["sample"]] == ["item1"]


def test_the_row_the_crawler_builds_is_what_the_repository_stores(pg_engine, monkeypatch):
    from connectors.sharepoint import purview_labels as pl

    repo = _make_repo(pg_engine, monkeypatch)
    item = {"id": "item9", "name": "Quarterly Plan.DOCX", "size": 2048, "cTag": "c-9", "eTag": "e-9"}
    reading = pl.Reading(pl.LabelOutcome.LABELLED, 200, "", (OLD_LABEL,), 412)

    row = pl.observation_row(
        item,
        connection_id="conn1",
        scope_id="b!drive1",
        drive_id="b!drive1",
        reading=reading,
        decision=pl.LabelDecision.SKIP_LABEL,
        purged=True,
    )
    repo.record(row)

    stored = repo.get("conn1", "item9")
    assert (stored["ext"], stored["size_bytes"], stored["ctag"], stored["etag"]) == ("docx", 2048, "c-9", "e-9")
    assert (stored["outcome"], stored["decision"], stored["label_ids"], stored["latency_ms"]) == (
        "labelled",
        "skip_label",
        [OLD_LABEL],
        412,
    )
    assert stored["purged_at"] is not None
    assert "Quarterly" not in repr(stored)


def test_the_ctag_verdict_is_recorded_when_the_label_changes_and_not_recomputed_later(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.record(_row(label_ids=(), outcome="no_label", ctag="ctag-A"))

    repo.record(_row(label_ids=(OLD_LABEL,), ctag="ctag-A"))
    assert repo.get("conn1", "item1")["ctag_moved"] is False

    repo.record(_row(label_ids=(OLD_LABEL,), ctag="ctag-B"))
    later = repo.get("conn1", "item1")
    assert (later["ctag"], later["ctag_moved"]) == ("ctag-B", False)
    changes = repo.summary("conn1")["label_changes"]
    assert (changes["total"], changes["ctag_moved"], changes["ctag_unchanged"]) == (1, 0, 1)


def test_an_encrypted_response_is_not_a_label_removal(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.record(_row(label_ids=(OLD_LABEL,), ctag="ctag-A"))

    repo.record(_row(outcome="unreadable_encrypted", label_ids=(), ctag="ctag-B"))

    kept = repo.get("conn1", "item1")
    assert (kept["outcome"], kept["label_ids"], kept["ctag"], kept["label_changed_at"]) == (
        "unreadable_encrypted",
        [OLD_LABEL],
        "ctag-A",
        None,
    )


def test_a_purge_is_recorded_whatever_the_outcome_of_the_read_that_caused_it(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.record(_row(label_ids=(OLD_LABEL,), decision="audit_only"))
    assert repo.get("conn1", "item1")["purged_at"] is None

    repo.record(_row(outcome="unreadable_encrypted", label_ids=(), decision="skip_unreadable", purged=True))

    purged = repo.get("conn1", "item1")
    assert (purged["label_ids"], purged["outcome"]) == ([OLD_LABEL], "unreadable_encrypted")
    assert purged["purged_at"] is not None
    assert repo.summary("conn1")["totals"]["purged"] == 1

    repo.record(_row(outcome="throttled", label_ids=(), decision="skip_unread"))
    assert repo.get("conn1", "item1")["purged_at"] is not None


def test_the_drill_down_pages_by_cursor_without_skipping_or_repeating(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    for item_id in ("a", "b", "c", "d", "e"):
        repo.record(_row(item_id=item_id))

    seen, after = [], None
    for _ in range(5):
        rows, has_more = repo.items("conn1", limit=2, after=after)
        seen.extend(r["item_id"] for r in rows)
        if not has_more:
            break
        after = (datetime.fromisoformat(rows[-1]["last_seen_at"]), rows[-1]["item_id"])

    assert sorted(seen) == ["a", "b", "c", "d", "e"]
    assert len(seen) == len(set(seen))


def test_summary_and_drill_down_agree_and_hold_no_names(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.record(_row(item_id="a", decision="skip_label", purged=True))
    repo.record(_row(item_id="b", outcome="no_label", label_ids=()))
    repo.record(_row(item_id="c", outcome="unreadable_encrypted", label_ids=()))
    repo.record(_row(item_id="d", label_ids=(OLD_LABEL,), decision="audit_only"))

    summary = repo.summary("conn1")

    assert summary["totals"]["items"] == 4
    assert (summary["totals"]["skipped"], summary["totals"]["would_skip"], summary["totals"]["purged"]) == (1, 1, 1)
    assert summary["by_outcome"] == {"labelled": 2, "no_label": 1, "unreadable_encrypted": 1}
    assert summary["by_label"] == {OLD_LABEL: 2}
    assert summary["by_extension"] == [{"ext": "docx", "outcome": "unreadable_encrypted", "count": 1}]
    items, has_more = repo.items("conn1", label_id=OLD_LABEL.upper(), decision="audit_only")
    assert (has_more, [i["item_id"] for i in items]) == (False, ["d"])
    assert not {"name", "path", "filename"} & set(items[0])


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def graph_stub(monkeypatch):
    import httpx

    from app.api import admin_sharepoint
    from connectors.sharepoint import graph_client

    async def token_stub(*_args, **_kwargs):
        return "tok"

    class Settings:
        tenant_id = "t"
        client_id = "c"
        private_key = "pem"
        client_secret = ""

    monkeypatch.setattr(admin_sharepoint, "resolve_sharepoint_settings", lambda _row: Settings())
    monkeypatch.setattr(admin_sharepoint, "get_app_token", token_stub)

    def respond(status, body):
        monkeypatch.setattr(
            graph_client,
            "_http_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(status, json=body))),
        )

    return respond


def _create_connection(client, token):
    created = client.post(
        "/api/admin/source-connections",
        json={"name": "sp", "source_type": "sharepoint", "config": {"tenant_id": "t", "client_id": "c"}},
        headers=_auth(token),
    )
    return created.json()["id"]


def test_admin_surface_validates_settings_summarizes_and_probes(tmp_path, monkeypatch, pg_engine_at_head, graph_stub):
    import src.repositories as repos
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine_at_head)
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")

    def save(label_filter):
        return client.post(
            "/api/admin/server-config",
            json={"sections": {"sharepoint": {"label_filter": label_filter}}},
            headers=_auth(token),
        )

    assert save({"mode": "enforce", "excluded_label_ids": ["not-a-guid"]}).status_code == 422
    assert save({"mode": "enforce", "excluded_label_ids": [OLD_LABEL], "max_reads_per_run": 5}).status_code == 422
    assert save({"mode": "enforce", "excluded_label_ids": [OLD_LABEL]}).status_code == 200

    connection_id = _create_connection(client, token)
    url = f"/api/admin/sharepoint/connections/{connection_id}/labels"
    repo = repos.sharepoint_label_observations_repo()
    repo.record({**_row(item_id="a", decision="skip_label", purged=True), "connection_id": connection_id})

    summary = client.get(f"{url}/summary", headers=_auth(token)).json()
    assert summary["settings"]["mode"] == "enforce"
    assert summary["settings"]["applies_to_connection"] is True
    assert (summary["totals"]["skipped"], summary["by_label"]) == (1, {OLD_LABEL: 1})
    items = client.get(f"{url}/items", params={"label_id": OLD_LABEL, "outcome": "labelled"}, headers=_auth(token))
    assert [i["item_id"] for i in items.json()["data"]] == ["a"]
    assert client.get(f"{url}/items", params={"outcome": "bogus"}, headers=_auth(token)).status_code == 422
    assert client.get(f"{url}/items", params={"cursor": "garbage"}, headers=_auth(token)).status_code == 400
    repo.record({**_row(item_id="b"), "connection_id": connection_id})
    first = client.get(f"{url}/items", params={"limit": 1}, headers=_auth(token)).json()
    assert first["has_more"] is True
    second = client.get(f"{url}/items", params={"limit": 1, "cursor": first["next_cursor"]}, headers=_auth(token))
    assert [i["item_id"] for i in first["data"] + second.json()["data"]] == ["b", "a"]
    assert second.json()["has_more"] is False
    missing = client.get("/api/admin/sharepoint/connections/missing/labels/summary", headers=_auth(token))
    assert missing.status_code == 404

    graph_stub(200, {"labels": [{"sensitivityLabelId": OLD_LABEL}]})
    probe = client.post(f"{url}/probe", json={"drive_id": "b!drive1", "item_id": "item1"}, headers=_auth(token)).json()
    assert (probe["outcome"], probe["label_ids"], probe["decision_if_enforced"]) == (
        "labelled",
        [OLD_LABEL],
        "skip_label",
    )
    assert repo.get(connection_id, "item1") is None
    for bad_item in ("../x", ".."):
        bad = client.post(f"{url}/probe", json={"drive_id": "b!drive1", "item_id": bad_item}, headers=_auth(token))
        assert bad.status_code == 422


def test_cli_summary_items_and_probe_reach_the_routes(seeded_app_both, cli_client_both, graph_stub, monkeypatch):
    import json

    import src.repositories as repos

    client, token = seeded_app_both["client"], seeded_app_both["admin_token"]
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
    connection_id = _create_connection(client, token)
    repos.sharepoint_label_observations_repo().record(
        {**_row(item_id="a", decision="audit_only"), "connection_id": connection_id}
    )
    invoke = cli_client_both["invoke"]

    summary = invoke(["admin", "sharepoint", "labels", "summary", connection_id, "--json"])
    assert summary.exit_code == 0, summary.output
    assert json.loads(summary.stdout)["totals"]["would_skip"] == 1
    assert invoke(["admin", "sharepoint", "labels", "summary", connection_id]).exit_code == 0
    items = invoke(["admin", "sharepoint", "labels", "items", connection_id, "--outcome", "labelled", "--json"])
    assert items.exit_code == 0, items.output
    assert [i["item_id"] for i in json.loads(items.stdout)["data"]] == ["a"]
    assert invoke(["admin", "sharepoint", "labels", "items", connection_id, "--changed"]).exit_code == 0

    graph_stub(415, {"error": {"code": "notSupported"}})
    probe = invoke(["admin", "sharepoint", "labels", "probe", connection_id, "b!drive1", "item1", "--json"])
    assert probe.exit_code == 0, probe.output
    assert json.loads(probe.stdout)["outcome"] == "unreadable_encrypted"
