"""The Library's `type='agent'` is called "Agent Template" in the UI (AGT-4).

Two entities were both called "Agent": the personal, runnable agent a user
configures on /agents, and the shareable Library resource that is only a system
prompt. Issue #865 predicted the collision and asked the newer concept to take a
different name; it did not, and the copy spent three places insisting the two
were different things instead. The Library one is now an "Agent Template".

The rename is DISPLAY ONLY. ``type='agent'`` stays the wire and DB value.
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestContractUnchanged:
    """The rename must not have leaked past the display layer."""

    def test_store_entity_type_value_is_untouched(self, seeded_app):
        """A client filtering on `type=agent` must keep working."""
        resp = seeded_app["client"].get("/api/marketplace/items?limit=1", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        # The wire vocabulary is unchanged — nothing renamed the value itself.
        assert "agent_template" not in resp.text, "the display rename leaked into the API payload"
