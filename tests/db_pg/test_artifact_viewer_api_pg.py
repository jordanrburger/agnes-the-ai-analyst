from __future__ import annotations

import types

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
OWNER, BOB, CAROL, DAVE = "analyst1", "vbob1", "vcarol1", "vdave1"
ADMIN = "admin1"
EMAILS = {OWNER: "analyst@test.com", BOB: "vbob@test.com", CAROL: "vcarol@test.com", DAVE: "vdave@test.com"}
OWN_AGENT = "agt-own"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setattr("app.api.sharing.notify_new_grantees", lambda *a, **k: None)


@pytest.fixture
def switches(monkeypatch):
    import app.switches

    state: dict[str, bool] = {"artifact_reader_version": True}
    real = app.switches.switch_value
    monkeypatch.setattr("app.switches.switch_value", lambda name: state[name] if name in state else real(name))
    return state


@pytest.fixture
def world(state_backend, seeded_app_both, switches):
    if state_backend != "pg":
        pytest.skip("the artifact viewer API reads Postgres-only state (A3 ratchet)")
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id=BOB, email=EMAILS[BOB], name="Bob")
    users_repo().create(id=CAROL, email=EMAILS[CAROL], name="Carol")
    _sql("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now())", id=DAVE, e=EMAILS[DAVE])
    client = seeded_app_both["client"]
    tokens = {uid: {"Authorization": f"Bearer {create_access_token(uid, EMAILS[uid])}"} for uid in EMAILS}
    tokens[ADMIN] = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    return types.SimpleNamespace(client=client, tokens=tokens, switches=switches)


def _sql(statement: str, **params) -> None:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text(statement), params)


def _create(world, who: str = OWNER) -> dict:
    created = world.client.post(
        "/api/artifacts",
        json={"markdown": "# One\n\nfirst", "title": "Viewer report", "summary": "First summary"},
        headers=world.tokens[who],
    )
    assert created.status_code == 201, created.text
    return created.json()


def _share(world, artifact: dict, who: str = OWNER, **body) -> None:
    response = world.client.put(f"/api/sharing/artifact/{artifact['id']}", json=body, headers=world.tokens[who])
    assert response.status_code == 200, response.text


def _publish(world, artifact: dict, base: int, who: str = CAROL, summary: str = "Second summary") -> int:
    response = world.client.post(
        f"/api/artifacts/{artifact['id']}/versions",
        json={"markdown": f"# Next\n\n{summary}", "base_version": base, "summary": summary},
        headers=world.tokens[who],
    )
    assert response.status_code == 201, response.text
    return int(response.json()["number"])


def _approve(artifact: dict, number: int) -> None:
    from src.artifacts.code_review import POLICY_VERSION

    _sql(
        "UPDATE artifact_versions SET code_review_state = 'approved', code_review_policy = :p "
        "WHERE artifact_id = :id AND number = :n",
        p=POLICY_VERSION,
        id=artifact["id"],
        n=number,
    )


def _viewer_mode(artifact: dict) -> None:
    from src.repositories import artifacts_repo

    artifacts_repo().set_data_settings(artifact["id"], data_mode="viewer", data_identity_user_id=None)


def _author(artifact: dict, number: int, user_id: str) -> None:
    _sql(
        "UPDATE artifact_versions SET author_user_id = :a WHERE artifact_id = :id AND number = :n",
        a=user_id,
        id=artifact["id"],
        n=number,
    )


def _team(world, artifact: dict) -> None:
    _share(
        world,
        artifact,
        users=[
            {"email": EMAILS[BOB], "level": "read"},
            {"email": EMAILS[DAVE], "level": "contribute"},
            {"email": EMAILS[CAROL], "level": "manage"},
        ],
    )


def _versions(world, count: int = 2) -> dict:
    artifact = _create(world)
    _team(world, artifact)
    summaries = {2: "Second summary", 3: "Third summary"}
    for base in range(1, count):
        _publish(world, artifact, base, summary=summaries[base + 1])
    _viewer_mode(artifact)
    return artifact


def _get(world, artifact: dict, who: str, include: str = "viewer") -> dict:
    query = f"?include={include}" if include else ""
    response = world.client.get(f"/api/artifacts/{artifact['id']}{query}", headers=world.tokens[who])
    assert response.status_code == 200, response.text
    return response.json()


def _as(world, principal, artifact: dict, include: str = "viewer", path: str = "") -> dict:
    from app.auth.dependencies import get_current_user

    world.client.app.dependency_overrides[get_current_user] = lambda: principal
    try:
        response = world.client.get(f"/api/artifacts/{artifact['id']}{path}?include={include}")
    finally:
        world.client.app.dependency_overrides.pop(get_current_user, None)
    assert response.status_code == 200, response.text
    return response.json()


def _principals(person: str, artifact_id: str) -> dict:
    from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal

    scope = {"artifact": frozenset({artifact_id})}
    return {
        "agent": AgentPrincipal(
            session_id="s-agent",
            agent_id="agt-reader",
            owner_user_id=person,
            owner_email=EMAILS[person],
            intersection=scope,
            caller_user_id=person,
            caller_email=EMAILS[person],
        ),
        "co_session": SessionPrincipal(
            session_id="s-co",
            participant_user_ids=[person, CAROL],
            participant_emails=[EMAILS[person], EMAILS[CAROL]],
            intersection=scope,
        ),
        "data_app": DataAppViewerPrincipal(
            slug="app",
            app_id="app-1",
            owner_user_id=OWNER,
            owner_email=EMAILS[OWNER],
            viewer_user_id=person,
            viewer_email=EMAILS[person],
            intersection=scope,
        ),
    }


def _own_agent(owner: str, owner_email: str):
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="s-own",
        agent_id=OWN_AGENT,
        owner_user_id=owner,
        owner_email=owner_email,
        intersection={"artifact": frozenset()},
        caller_user_id=owner,
        caller_email=owner_email,
    )


def _recording(monkeypatch, factory: str, method: str) -> list:
    from src import repositories

    calls: list = []
    real = getattr(repositories, factory)

    class _Recording:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            attr = getattr(self._inner, name)
            if name != method:
                return attr

            def recorded(*args, **kwargs):
                calls.append(args)
                return attr(*args, **kwargs)

            return recorded

    monkeypatch.setattr(f"src.repositories.{factory}", lambda: _Recording(real()))
    return calls


@pytest.mark.parametrize("viewer_on", [True, False])
def test_readers_get_the_reader_version_and_its_metadata_and_editors_the_current_one(world, viewer_on):
    world.switches["artifact_viewer"] = viewer_on
    artifact = _versions(world)
    _approve(artifact, 1)
    _author(artifact, 1, BOB)

    for who in (BOB, DAVE):
        seen = _get(world, artifact, who)
        assert (seen["head_version"], seen["head_summary"]) == (1, "First summary"), who
    assert _get(world, artifact, BOB)["viewer"]["can_edit_summary"] is True
    assert _get(world, artifact, DAVE)["viewer"]["can_edit_summary"] is False
    for who in (CAROL, OWNER):
        current = _get(world, artifact, who)
        assert (current["head_version"], current["head_summary"]) == (2, "Second summary"), who
        assert current["viewer"]["can_edit_summary"] is True
    plain = world.client.get(f"/api/artifacts/{artifact['id']}", headers=world.tokens[BOB]).json()
    assert plain["head_version"] == 1
    history = world.client.get(f"/api/artifacts/{artifact['id']}/versions", headers=world.tokens[BOB]).json()
    assert (history["head_version"], history["reader_version"]) == (2, 1)


def test_readers_get_the_current_version_without_an_approved_one_or_with_the_switch_off(world):
    artifact = _versions(world)
    assert _get(world, artifact, BOB)["head_version"] == 2
    _approve(artifact, 1)
    assert _get(world, artifact, BOB)["head_version"] == 1
    world.switches["artifact_reader_version"] = False
    assert _get(world, artifact, BOB)["head_version"] == 2


def test_a_pinned_current_version_caps_what_readers_get(world):
    artifact = _versions(world, 3)
    _approve(artifact, 2)
    assert _get(world, artifact, BOB)["head_version"] == 2
    assert _get(world, artifact, CAROL)["head_version"] == 3
    _sql("UPDATE artifacts SET head_mode = 'pinned', head_version = 1 WHERE id = :id", id=artifact["id"])
    for who in (BOB, CAROL):
        seen = _get(world, artifact, who)
        assert (seen["head_version"], seen["head_summary"]) == (1, "First summary"), who


@pytest.mark.parametrize("kind", ["agent", "co_session", "data_app"])
def test_a_restricted_principal_never_gets_the_persons_last_read_or_tags(world, monkeypatch, kind):
    from src.repositories import artifact_reads_repo

    artifact = _create(world)
    _team(world, artifact)
    _author(artifact, 1, BOB)
    _sql("UPDATE artifacts SET readership_enabled = TRUE WHERE id = :id", id=artifact["id"])
    artifact_reads_repo().record(artifact_id=artifact["id"], version_number=1, user_id=BOB)

    own = _get(world, artifact, BOB)["viewer"]
    assert own["last_read"]["version"] == 1
    assert own["my_tags"] == []
    assert own["can_edit_summary"] is True

    reads = _recording(monkeypatch, "artifact_reads_repo", "readers")
    tags = _recording(monkeypatch, "artifact_user_tags_repo", "tags_on")
    viewer = _as(world, _principals(BOB, artifact["id"])[kind], artifact)["viewer"]
    assert viewer["level"] == "read"
    assert viewer["last_read"] is None
    assert viewer["my_tags"] is None
    assert viewer["can_edit_summary"] is False
    assert reads == [] and tags == []


def test_a_restricted_editor_gets_no_list_of_the_persons_agents(world, monkeypatch):
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    artifact = _create(world)
    _sql("UPDATE artifacts SET created_by_agent_id = :a WHERE id = :id", a=OWN_AGENT, id=artifact["id"])
    listed = _recording(monkeypatch, "agents_repo", "list_for_user")

    _get(world, artifact, OWNER, include="settings")
    assert (OWNER,) in listed

    listed.clear()
    agent = _own_agent(OWNER, EMAILS[OWNER])
    body = _as(world, agent, artifact, include="settings")
    assert body["viewer"]["level"] == "owner"
    assert body["viewer"]["can_edit_summary"] is True
    assert body["settings"]["chat_agent_options"] == [{"value": "", "label": "None"}]
    page = _as(world, agent, artifact, path="/page-context")
    assert page["chat_agent_options"] == [{"value": "", "label": "None"}]
    assert listed == []


def test_an_admins_agent_and_narrowed_credential_are_not_admin_in_the_viewer(world):
    from src.repositories import users_repo

    artifact = _create(world, ADMIN)
    _sql("UPDATE artifacts SET created_by_agent_id = :a WHERE id = :id", a=OWN_AGENT, id=artifact["id"])
    admin_email = users_repo().get_by_id(ADMIN)["email"]

    own = _get(world, artifact, ADMIN, include="settings")
    assert own["viewer"]["is_admin"] is True
    assert own["settings"]["viewer_authors"]["group_id"] is not None

    narrowed = {**users_repo().get_by_id(ADMIN), "credential_surface": "stack"}
    for principal in (_own_agent(ADMIN, admin_email), narrowed):
        body = _as(world, principal, artifact, include="settings")
        assert body["viewer"]["is_admin"] is False
        assert body["settings"]["viewer_authors"]["group_id"] is None
        assert body["settings"]["other_service_accounts"] == 0


@pytest.mark.parametrize("covers_reads", [True, False])
def test_a_paused_admin_reaches_the_viewer_as_admin_only_while_the_pause_spares_reads(world, covers_reads):
    world.switches["admin_pause_covers_reads"] = covers_reads
    artifact = _create(world, ADMIN)
    paused = {**world.tokens[ADMIN], "Cookie": "agnes_elevation=paused"}
    response = world.client.get(f"/api/artifacts/{artifact['id']}?include=settings", headers=paused)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["viewer"]["is_admin"] is (not covers_reads)
    assert (body["settings"]["viewer_authors"]["group_id"] is not None) is (not covers_reads)


@pytest.mark.parametrize("viewer_on", [True, False])
def test_a_signed_in_reader_sees_a_nameless_authors_email(world, viewer_on):
    world.switches["artifact_viewer"] = viewer_on
    artifact = _versions(world)
    _author(artifact, 1, DAVE)
    history = world.client.get(f"/api/artifacts/{artifact['id']}/versions", headers=world.tokens[BOB]).json()
    labels = {v["number"]: v["author_name"] for v in history["data"]}
    assert labels == {1: EMAILS[DAVE], 2: "Carol"}


def _design(artifact: dict, number: int, ref: str) -> None:
    _sql(
        "UPDATE artifact_versions SET design_system_ref = :r, design_system_ref_state = 'unresolved' "
        "WHERE artifact_id = :id AND number = :n",
        r=ref,
        id=artifact["id"],
        n=number,
    )


def _page_context(world, artifact: dict, who: str) -> dict:
    response = world.client.get(f"/api/artifacts/{artifact['id']}/page-context", headers=world.tokens[who])
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("reader_authored", [1, 2])
def test_the_detail_page_context_describes_the_version_the_caller_is_shown(world, reader_authored):
    world.switches["artifact_viewer"] = False
    artifact = _versions(world)
    _approve(artifact, 1)
    _author(artifact, reader_authored, BOB)
    _design(artifact, 1, "ds_first@1")
    _design(artifact, 2, "ds_second@1")

    reader = _page_context(world, artifact, BOB)
    assert _get(world, artifact, BOB, include="")["head_version"] == 1
    assert reader["can_edit_summary"] is (reader_authored == 1)
    assert reader["head_design_system"]["label"] == "ds_first@1"

    editor = _page_context(world, artifact, CAROL)
    assert _get(world, artifact, CAROL, include="")["head_version"] == 2
    assert editor["can_edit_summary"] is True
    assert editor["head_design_system"]["label"] == "ds_second@1"


def test_a_restricted_principal_gets_no_summary_authorship_hint_on_the_detail_page(world):
    artifact = _create(world)
    _team(world, artifact)
    _author(artifact, 1, BOB)
    assert _page_context(world, artifact, BOB)["can_edit_summary"] is True
    agent = _principals(BOB, artifact["id"])["agent"]
    assert _as(world, agent, artifact, path="/page-context")["can_edit_summary"] is False


def test_the_knowledge_bundle_describes_the_reader_version_to_readers(world):
    world.switches["artifact_knowledge_spaces"] = True
    artifact = _versions(world)
    _approve(artifact, 1)
    for who, number, summary in ((BOB, 1, "First summary"), (CAROL, 2, "Second summary")):
        response = world.client.get(f"/api/artifacts/{artifact['id']}/knowledge", headers=world.tokens[who])
        assert response.status_code == 200, response.text
        bundle = response.json()
        assert bundle["artifact"]["head_version"] == number, who
        assert bundle["artifact"]["head_summary"] == summary, who
        assert bundle["outline"]["version"] == number, who
        assert bundle["as_of"]["head_version"] == number, who


def test_the_collaborative_seat_reads_the_reader_versions_summary_to_a_reader(world, monkeypatch):
    from app.api import collaborative_artifact as ca

    artifact = _versions(world)
    _approve(artifact, 1)
    members = {BOB, CAROL}
    monkeypatch.setattr(
        "src.repositories.chat_channel_repo",
        lambda: types.SimpleNamespace(
            get_member=lambda channel_id, user_id: {"user_id": user_id} if user_id in members else None
        ),
    )
    channel = {"id": "ch-seat", "kind": "collaborative_session", "artifact_id": artifact["id"]}
    for who, number, summary in ((BOB, 1, "First summary"), (CAROL, 2, "Second summary")):
        seat = types.SimpleNamespace(thread_id="th", turn_id="turn-1", actor_user_id=who, agent_id="agent-1")
        out = ca.seat_session_artifact((seat, channel))
        assert (out["version"], out["summary"]) == (number, summary), who
