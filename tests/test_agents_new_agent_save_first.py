from __future__ import annotations

import json
import re


def test_the_page_carries_the_template_prefill(seeded_app):
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    resp = client.get("/agents/build?template=builtin:account-brief", headers=headers)
    assert resp.status_code == 200
    m = re.search(r'<script type="application/json" id="ag-template-prefill">(.*?)</script>', resp.text)
    assert m
    data = json.loads(m.group(1))
    assert data["id"] == "builtin:account-brief"
    assert data["fields"]["name"] == "Account brief"
    assert data["fields"]["role"]


def test_an_unknown_template_reaches_the_page_as_a_reason(seeded_app):
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    resp = client.get("/agents/build?template=builtin:no-such-template", headers=headers)
    m = re.search(r'<script type="application/json" id="ag-template-prefill">(.*?)</script>', resp.text)
    assert m
    assert json.loads(m.group(1)) == {"id": "builtin:no-such-template", "error": "it is not available to you."}


def _page_json(resp, element_id: str):
    m = re.search(rf'<script type="application/json" id="{element_id}">(.*?)</script>', resp.text)
    assert m, element_id
    return json.loads(m.group(1))


def test_the_template_prefill_carries_its_schedule_and_the_data_it_cannot_find(seeded_app):
    from src.repositories import data_packages_repo

    data_packages_repo().create(
        name="CRM", slug="prefill-gap-crm", description=None, icon=None, color=None, created_by="test"
    )
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    resp = client.get("/agents/build?template=builtin:pipeline-hygiene-review", headers=headers)
    fields = _page_json(resp, "ag-template-prefill")["fields"]
    assert fields["suggested_schedule"]["cadence"] == "cron 0 7 * * 1"
    assert fields["suggested_schedule"]["prompt"]
    assert fields["data_gaps"] == [
        {"name": "crm", "state": "no_access"},
        {"name": "pipeline", "state": "missing"},
    ]


def test_the_page_names_attached_data_the_owner_can_no_longer_see(seeded_app):
    from src.repositories import agents_repo, data_packages_repo

    hidden = data_packages_repo().create(
        name="Pipeline", slug="attached-hidden-pkg", description=None, icon=None, color=None, created_by="test"
    )
    deleted = data_packages_repo().create(
        name="Old", slug="attached-deleted-pkg", description=None, icon=None, color=None, created_by="test"
    )
    data_packages_repo().delete(deleted)
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    created = client.post("/api/v1/agents", json={"name": "Lost sources"}, headers=headers)
    assert created.status_code == 201, created.text
    agents_repo().update(created.json()["id"], knowledge=json.dumps([hidden, deleted]))

    names = _page_json(client.get("/agents/build", headers=headers), "ag-attached-names")
    assert names.get(hidden) == "Pipeline"
    assert deleted not in names
