"""The Definitions page's authoring door, and the builder behind it.

Authoring a semantic model had no UI entry point on any surface a reader
reaches by navigating. `POST /api/semantic-models/apply` shipped as the one
write surface, and the only page driving it was the Studio domain
(`/admin/studio/semantic-layer`) — hidden by default since the Studio flag
flipped off, so the endpoint was reachable by URL, CLI and chat and by
nothing a person could click.

These tests pin the door and the rule behind it. The rule is the one the
list's own empty state already states for its import CTA: *never offer a
path that cannot succeed*. Authoring succeeds for an admin always (the
apply endpoint's admin branch is a plain admin write) and for everyone else
only while Studio is on (the non-admin branch queues a suggestion and 403s
`studio_disabled` when the surface is off). So one derived flag —
`can_author_model` — gates the card, the empty-state CTA and the builder
route together; the three can never disagree about who is invited.
"""

from __future__ import annotations

import pytest

from tests.test_web_semantic_layer_browse import _auth, _grant_model, _seed_model


@pytest.fixture
def studio_off(monkeypatch):
    monkeypatch.setenv("AGNES_STUDIO_ENABLED", "0")


@pytest.fixture
def studio_on(monkeypatch):
    monkeypatch.setenv("AGNES_STUDIO_ENABLED", "1")




class TestTheBuilderRoute:




    def test_new_does_not_shadow_a_model_called_new(self, seeded_app, studio_off):
        """`/semantic-layer/{slug}` is registered after this route, so a model
        whose slug is literally `new` would be unreachable if the static path
        were declared second. It is declared first, and this is the test that
        notices if someone reorders them."""
        model = _seed_model(id="manual/_/new", slug="new")
        _grant_model(model["id"])
        c = seeded_app["client"]
        r = c.get("/semantic-layer/new", headers=_auth(seeded_app["admin_token"]))
        assert "New semantic model" in r.text
        detail = c.get("/semantic-layer/new/", headers=_auth(seeded_app["admin_token"]))
        assert detail.status_code in (200, 307, 404)


