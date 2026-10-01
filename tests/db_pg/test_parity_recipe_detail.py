from __future__ import annotations

import uuid

from src.repositories import recipes_repo, table_registry_repo


def _auth(seeded_app_both, who="admin"):
    return {"Authorization": f"Bearer {seeded_app_both[f'{who}_token']}"}


def _seed_table(name: str) -> str:
    tid = str(uuid.uuid4())
    table_registry_repo().register(id=tid, name=name, source_type="local", query_mode="local")
    return tid


def _seed_recipe(slug: str, related_table_ids=None, status: str = "prod") -> str:
    return recipes_repo().create(
        slug=slug,
        title="Detail Probe",
        description="probe",
        icon=None,
        color=None,
        sql_template="SELECT 1",
        related_table_ids=related_table_ids,
        status=status,
        created_by="admin1",
    )


def test_detail_resolves_related_tables(seeded_app_both):
    tid = _seed_table("detail_probe_orders")
    _seed_recipe("detail-parity-probe", related_table_ids=[tid, "no-such-table"])
    r = seeded_app_both["client"].get(
        "/api/recipes/detail-parity-probe/detail", headers=_auth(seeded_app_both)
    )
    assert r.status_code == 200, f"[{seeded_app_both['backend']}] {r.text}"
    body = r.json()
    assert body["slug"] == "detail-parity-probe"
    assert body["related_tables"] == [{"id": tid, "name": "detail_probe_orders"}]


def test_detail_hides_ungranted_recipe_from_analyst(seeded_app_both):
    _seed_recipe("detail-parity-hidden")
    r = seeded_app_both["client"].get(
        "/api/recipes/detail-parity-hidden/detail", headers=_auth(seeded_app_both, "analyst")
    )
    assert r.status_code == 404, f"[{seeded_app_both['backend']}] {r.text}"
