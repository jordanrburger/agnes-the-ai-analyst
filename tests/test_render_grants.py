from __future__ import annotations

import pytest

from app.auth.session_principal import AgentPrincipal
from app.render import grants
from app.render import principal as render_principal

HOST = "hub.agnes.example.com"
SHARE = "shareR1"
ARTIFACT = {
    "id": "art_r1",
    "share_id": SHARE,
    "owner_user_id": "owner1",
    "status": "active",
    "head_version": 1,
    "visibility": "instance",
}
PERSON = {"id": "person1", "email": "person@test.com", "active": True}


def _agent(artifact_ids: set[str]) -> AgentPrincipal:
    return AgentPrincipal(
        session_id="sess1",
        agent_id="agent1",
        owner_user_id="person1",
        owner_email="person@test.com",
        intersection={"artifact": frozenset(artifact_ids)},
        caller_user_id="person1",
        caller_email="person@test.com",
    )


class _Jobs:
    def __init__(self, job: dict) -> None:
        self.job = job

    def running_for(self, job_id: str, user_id: str) -> bool:
        return self.job["id"] == job_id and self.job["user_id"] == user_id and self.job["status"] == "running"

    def get(self, job_id: str) -> dict | None:
        return self.job if self.job["id"] == job_id else None


class _Artifacts:
    def __init__(self) -> None:
        self.artifact = dict(ARTIFACT)

    def get(self, artifact_id: str) -> dict | None:
        return self.artifact if artifact_id == ARTIFACT["id"] else None

    def get_by_share_id(self, share_id: str) -> dict | None:
        return self.artifact if share_id == SHARE else None

    def get_version(self, artifact_id: str, number: int) -> dict | None:
        if artifact_id == ARTIFACT["id"] and number == 1:
            return {"state": "live", "html_sha256": "abc"}
        return None


class _Users:
    def get_by_id(self, user_id: str) -> dict | None:
        return dict(PERSON) if user_id == PERSON["id"] else None


@pytest.fixture
def world(monkeypatch):
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    state = {"switch": True, "person_level": "read", "live": {"artifact": frozenset({ARTIFACT["id"]})}}
    jobs = _Jobs(
        {
            "id": "a" * 32,
            "user_id": "person1",
            "status": "running",
            "artifact_id": ARTIFACT["id"],
            "version_number": 1,
            "version_sha256": "abc",
            "principal": None,
        }
    )
    artifacts = _Artifacts()
    monkeypatch.setattr("src.repositories.render_jobs_repo", lambda: jobs)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: artifacts)
    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    monkeypatch.setattr("app.render.settings.enabled", lambda: state["switch"])
    monkeypatch.setattr("app.artifacts.reader_auth.reader_level", lambda user, artifact: state["person_level"])
    monkeypatch.setattr("src.artifacts.secrets.password_active", lambda artifact: False)
    monkeypatch.setattr(render_principal, "_current_intersection", lambda original: state["live"])
    yield {"state": state, "jobs": jobs, "artifacts": artifacts}
    reset_coordination_for_tests()


def _mint(world, principal) -> str:
    world["jobs"].job["principal"] = render_principal.snapshot(principal) if principal is not None else None
    return grants.mint(world["jobs"].job, share_id=SHARE, host=HOST, ttl_s=60)


def _redeem(token: str):
    return grants.redeem(token, share_id=SHARE, number=1, host=HOST)


def test_an_agent_renders_a_private_artifact_it_can_read(world):
    token = _mint(world, _agent({ARTIFACT["id"]}))

    granted = _redeem(token)

    assert isinstance(granted, grants.RedeemedGrant)
    assert granted.artifact["id"] == ARTIFACT["id"]
    assert granted.user["id"] == "person1"
    assert granted.job_id == "a" * 32


def test_an_agent_cannot_open_an_artifact_outside_its_intersection(world):
    token = _mint(world, _agent({"some_other_artifact"}))

    assert _redeem(token) == "sign_in"


def test_an_agent_whose_scope_lost_the_artifact_after_queueing_is_refused(world):
    token = _mint(world, _agent({ARTIFACT["id"]}))
    world["state"]["live"] = {"artifact": frozenset()}

    assert _redeem(token) == "sign_in"


def test_an_agent_granted_beyond_its_owner_reads_without_a_personal_grant(world):
    world["state"]["person_level"] = None
    token = _mint(world, _agent({ARTIFACT["id"]}))

    assert isinstance(_redeem(token), grants.RedeemedGrant)


def test_a_person_whose_access_was_revoked_between_mint_and_redeem_opens_nothing(world):
    token = _mint(world, None)
    world["state"]["person_level"] = None

    assert _redeem(token) == "sign_in"


def test_a_grant_opens_once(world):
    token = _mint(world, _agent({ARTIFACT["id"]}))

    assert isinstance(_redeem(token), grants.RedeemedGrant)
    assert _redeem(token) == "sign_in"


def test_a_running_job_keeps_its_grant_after_the_switch_went_off_but_an_ended_one_does_not(world):
    switched = _mint(world, _agent({ARTIFACT["id"]}))
    ended = _mint(world, _agent({ARTIFACT["id"]}))
    world["state"]["switch"] = False
    assert isinstance(_redeem(switched), grants.RedeemedGrant)
    world["jobs"].job["status"] = "done"
    assert _redeem(ended) == "sign_in"


def test_a_grant_is_bound_to_its_version_host_and_content_hash(world):
    other_version = _mint(world, _agent({ARTIFACT["id"]}))
    other_host = _mint(world, _agent({ARTIFACT["id"]}))
    changed = _mint(world, _agent({ARTIFACT["id"]}))

    assert grants.redeem(other_version, share_id=SHARE, number=2, host=HOST) == "sign_in"
    assert grants.redeem(other_host, share_id=SHARE, number=1, host="evil.example.com") == "sign_in"
    world["jobs"].job["version_sha256"] = "different"
    assert _redeem(changed) == "sign_in"


def test_a_render_bound_asset_token_needs_a_running_job_and_current_access(world):
    _mint(world, _agent({ARTIFACT["id"]}))
    job_id = world["jobs"].job["id"]

    assert grants.binding_holds(job_id, "person1")
    assert not grants.binding_holds(job_id, "someone_else")
    world["state"]["live"] = {}
    assert not grants.binding_holds(job_id, "person1")
    world["state"]["live"] = {"artifact": frozenset({ARTIFACT["id"]})}
    world["jobs"].job["status"] = "done"
    assert not grants.binding_holds(job_id, "person1")


def test_the_principal_snapshot_round_trips_and_current_authority_narrows_it(world):
    agent = _agent({ARTIFACT["id"], "art_2"})
    world["state"]["live"] = {"artifact": frozenset({"art_2", "art_3"})}

    assert render_principal.restore(render_principal.snapshot(agent)) == agent
    assert render_principal.current(render_principal.snapshot(agent)).intersection == {"artifact": frozenset({"art_2"})}
    assert render_principal.caller_key(agent) != render_principal.caller_key(PERSON)


def test_render_bound_media_follow_the_agent_authority_not_the_persons(world, monkeypatch):
    from app.artifacts import asset_delivery

    _mint(world, _agent({ARTIFACT["id"]}))
    world["state"]["person_level"] = None
    world["artifacts"].artifact.update({"share_generation": 0, "password_epoch": 0})
    sha = "f" * 64
    claims = {
        "art": ARTIFACT["id"],
        "h": sha,
        "gen": 0,
        "sub": "person1",
        "bnd": {"sb": "render", "job": world["jobs"].job["id"]},
        "pep": 0,
        "pg": "home",
        "rev": 1,
    }

    class _Assets:
        def readable(self, artifact_id, digest, *, page_id, revision):
            return True

    monkeypatch.setattr(asset_delivery, "read_asset_token", lambda token, host: dict(claims))
    monkeypatch.setattr("app.artifacts.reader_auth._artifacts_host", lambda: HOST)
    monkeypatch.setattr("src.repositories.artifact_assets_repo", lambda: _Assets())

    assert asset_delivery._by_token(None, SHARE, sha, "token") is not None
    world["state"]["live"] = {}
    assert asset_delivery._by_token(None, SHARE, sha, "token") is None


def test_a_render_binding_level_needs_the_same_person_and_a_running_job(world):
    _mint(world, _agent({ARTIFACT["id"]}))
    job_id = world["jobs"].job["id"]
    artifact = world["artifacts"].artifact

    assert grants.binding_level(job_id, "person1", artifact) == "read"
    assert grants.binding_level(job_id, "someone_else", artifact) is None
    world["jobs"].job["status"] = "done"
    assert grants.binding_level(job_id, "person1", artifact) is None


class _Previews:
    def __init__(self) -> None:
        self.held = True

    def lease_holds(self, artifact_id: str, number: int, token: str) -> bool:
        return self.held and artifact_id == ARTIFACT["id"] and number == 1 and token == "lease1"


@pytest.mark.parametrize("change", ["none", "viewer", "trashed", "sha", "lease", "reuse", "authority"])
def test_a_preview_grant_opens_one_version_once_and_never_viewer_data(world, monkeypatch, change):
    from src.artifacts.previews import authority_of

    previews = _Previews()
    monkeypatch.setattr("src.repositories.artifact_previews_repo", lambda: previews)
    token = grants.mint_preview(
        artifact_id=ARTIFACT["id"],
        share_id=SHARE,
        number=1,
        html_sha256="other" if change == "sha" else "abc",
        lease_token="lease1",
        authority=authority_of(ARTIFACT),
        host=HOST,
        ttl_s=60,
    )
    artifact = world["artifacts"].artifact
    if change == "viewer":
        artifact["data_mode"] = "viewer"
    elif change == "trashed":
        artifact["status"] = "trashed"
    elif change == "lease":
        previews.held = False
    elif change == "authority":
        artifact["data_generation"] = 7
    elif change == "reuse":
        grants.redeem_preview(token, share_id=SHARE, number=1, host=HOST)

    granted = grants.redeem_preview(token, share_id=SHARE, number=1, host=HOST)

    if change == "none":
        assert isinstance(granted, grants.RedeemedPreview)
        assert grants.preview_binding_holds(grants.preview_binding(granted), artifact)
        artifact["data_mode"] = "viewer"
        assert not grants.preview_binding_holds(grants.preview_binding(granted), artifact)
    else:
        assert granted == "sign_in"


def test_a_storage_api_token_has_no_revocation_record_to_bind_a_render_to(monkeypatch):
    from starlette.requests import Request

    monkeypatch.setattr("app.auth.dependencies.is_local_dev_mode", lambda: False)
    request = Request({"type": "http", "headers": [(b"x-storageapi-token", b"kbc-token")], "method": "POST"})

    assert grants.request_credential(request) is None


def test_a_dev_bypass_render_binds_to_dev_mode_not_to_a_stale_cookie(monkeypatch):
    from starlette.requests import Request

    monkeypatch.setattr("app.auth.dependencies.is_local_dev_mode", lambda: True)
    request = Request(
        {"type": "http", "headers": [(b"cookie", b"access_token=stale-cookie")], "method": "POST", "state": {}}
    )
    request.state.token_payload = {"typ": "session"}

    record = grants.request_credential(request)

    assert record == {"k": "dev"}
    assert grants.credential_live(record, {"caller_key": "user:person1"})


def test_a_replayed_credential_expires_on_the_whole_second_as_the_jwt_check_does(monkeypatch):
    import time

    from app.auth.pat_resolver import resolve_verified_claims

    monkeypatch.setattr(time, "time", lambda: 1000.5)
    claims = {"sub": "person1", "iat": 900, "exp": 1000.9, "scope": "chat"}

    resolved, reason = resolve_verified_claims(claims, token_digest="0" * 64, replay=True)

    assert resolved is None and reason == "token_expired"


def test_a_bytes_bearer_still_resolves_as_it_did_before_the_claims_split(world):
    from app.auth.jwt import create_access_token
    from app.auth.pat_resolver import resolve_token_to_user

    token = create_access_token("person1", "person@test.com")

    user, reason = resolve_token_to_user(None, token.encode())

    assert reason is None and user["id"] == "person1"
