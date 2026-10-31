from __future__ import annotations

import json


def _context(seeded_app, **params):
    resp = seeded_app["client"].get(
        "/api/v1/agent-builder/page-context",
        params=params,
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_the_page_context_carries_the_template_prefill(seeded_app):
    data = _context(seeded_app, template="builtin:account-brief")["template_prefill"]
    assert data["id"] == "builtin:account-brief"
    assert data["fields"]["name"] == "Account brief"
    assert data["fields"]["role"]


def test_an_unknown_template_reaches_the_page_as_a_reason(seeded_app):
    data = _context(seeded_app, template="builtin:no-such-template")["template_prefill"]
    assert data == {"id": "builtin:no-such-template", "fields": None, "error": "it is not available to you."}


def test_the_template_prefill_carries_its_schedule_and_the_data_it_cannot_find(seeded_app):
    from src.repositories import data_packages_repo

    data_packages_repo().create(
        name="CRM", slug="prefill-gap-crm", description=None, icon=None, color=None, created_by="test"
    )
    fields = _context(seeded_app, template="builtin:pipeline-hygiene-review")["template_prefill"]["fields"]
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
    created = seeded_app["client"].post(
        "/api/v1/agents",
        json={"name": "Lost sources"},
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert created.status_code == 201, created.text
    agents_repo().update(created.json()["id"], knowledge=json.dumps([hidden, deleted]))

    names = _context(seeded_app)["attached_names"]
    assert names.get(hidden) == "Pipeline"
    assert deleted not in names
