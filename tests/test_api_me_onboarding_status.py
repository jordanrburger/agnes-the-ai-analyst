"""GET /api/me/onboarding-status — the self-scoped read behind the live /home
switch and `agnes onboarded status`. A pure read: no audit row, no side effect
(POST /api/me/onboarded is the writer)."""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_unauthenticated_is_rejected(seeded_app):
    r = seeded_app["client"].get("/api/me/onboarding-status")
    assert r.status_code == 401


def test_fresh_user_is_not_onboarded(seeded_app):
    r = seeded_app["client"].get("/api/me/onboarding-status", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200
    assert r.json() == {"onboarded": False, "last_pull_at": None}


def test_reflects_the_flag_after_the_cli_flips_it(seeded_app):
    client = seeded_app["client"]
    hdr = _auth(seeded_app["analyst_token"])
    assert (
        client.post("/api/me/onboarded", json={"source": "agnes_init", "onboarded": True}, headers=hdr).status_code
        == 200
    )
    assert client.get("/api/me/onboarding-status", headers=hdr).json()["onboarded"] is True
    # and back, so a wiped workspace can re-walk setup
    client.post("/api/me/onboarded", json={"source": "self_unmark", "onboarded": False}, headers=hdr)
    assert client.get("/api/me/onboarding-status", headers=hdr).json()["onboarded"] is False


def test_last_pull_is_iso_or_null(seeded_app):
    client = seeded_app["client"]
    hdr = _auth(seeded_app["analyst_token"])
    # GET /api/sync/manifest stamps users.last_pull_at as a side effect.
    client.get("/api/sync/manifest", headers=hdr)
    value = client.get("/api/me/onboarding-status", headers=hdr).json()["last_pull_at"]
    assert value is None or ("T" in value and value[:4].isdigit())


def test_read_writes_no_audit_row(seeded_app):
    from src.repositories import audit_repo

    client = seeded_app["client"]
    hdr = _auth(seeded_app["analyst_token"])
    before, _ = audit_repo().query(user_id="analyst1", limit=500)
    client.get("/api/me/onboarding-status", headers=hdr)
    after, _ = audit_repo().query(user_id="analyst1", limit=500)
    assert len(after) == len(before)
