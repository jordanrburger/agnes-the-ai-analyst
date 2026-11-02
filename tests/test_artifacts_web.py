"""Artifacts web section — `/artifacts`, the content system pages,
`/artifacts/{id}` (plan Task 11, spec §19).

Same DuckDB-side-service-faked idiom as `tests/test_artifacts_api.py`
(whose docstring explains why: `artifacts_repo()` and friends are
Postgres-only, A3 ratchet, so exercising the WEB routes' rendering/gating
logic against `seeded_app` needs `ArtifactsService` and
`require_artifact_level`'s gate faked via `app.dependency_overrides` /
`monkeypatch` — the real, unfaked end-to-end path is the PG contract
tests). The page routes call `app.api.artifacts._service` /
`_require_read` as PLAIN FUNCTIONS (not `Depends(...)`, see
`app/web/router.py`'s module note above the three routes), so THIS file's
fixture monkeypatches the module attributes directly rather than only
`app.dependency_overrides` — the mechanism `test_artifacts_api.py` uses
for its `Depends(...)`-bound routes.
"""

from __future__ import annotations


import pytest

from app.api import artifacts
from app.artifacts.access import human_id
from app.web import spa
from tests.artifacts.fakes import FakeObjectStore
from tests.test_artifacts_api import FakeArtifactsRepo, FakeCommentsRepo, _fake_require_level


class FakeDesignSystemsRepo:
    """Enough of `DesignSystemsPgRepository` for `svc.design_systems.list()`."""

    def list(self, *, owner_user_id=None, limit=200):
        return []


class FakeDecisionsRepo:
    def list(self, artifact_id):
        return []


class FakeExampleImportsRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def get(self, example_slug):
        return self.rows.get(example_slug)

    def list(self):
        return [self.rows[slug] for slug in sorted(self.rows)]

    def upsert(self, example_slug, artifact_id, version_number, content_digest, imported_by):
        self.rows[example_slug] = {
            "example_slug": example_slug,
            "artifact_id": artifact_id,
            "imported_version_number": version_number,
            "content_digest": content_digest,
            "imported_by": imported_by,
        }


def _fake_effective_level(user, artifact):
    if artifact["owner_user_id"] == human_id(user):
        return "owner"
    if artifact["visibility"] == "instance" and artifact["instance_audience"] == "everyone":
        return "read"
    return None


@pytest.fixture
def fake_repo() -> FakeArtifactsRepo:
    return FakeArtifactsRepo()


@pytest.fixture
def fake_comments_repo() -> FakeCommentsRepo:
    return FakeCommentsRepo()


@pytest.fixture
def fake_config() -> dict:
    return {
        "enabled": True,
        "host": "hub.agnes.example.com",
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
    }


@pytest.fixture
def fake_service(fake_repo, fake_comments_repo, fake_config):
    from app.instance_config import artifacts_limits
    from src.artifacts.decisions import Decisions
    from src.artifacts.service import ArtifactsService

    service = ArtifactsService(
        repo=fake_repo,
        comments_repo=fake_comments_repo,
        store=FakeObjectStore(),
        limits=artifacts_limits(),
        config=fake_config,
        design_systems_repo=FakeDesignSystemsRepo(),
    )
    service._decisions = Decisions(service, FakeDecisionsRepo())
    return service


@pytest.fixture
def web_client(seeded_app, fake_service, fake_repo, fake_config, monkeypatch):
    """`seeded_app`'s TestClient, with the Artifacts service/gate faked
    for both the REST-API `Depends(...)` path and the web pages' plain
    function calls."""
    app = seeded_app["client"].app
    service_dep, require_read_dep = artifacts._service, artifacts._require_read

    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: fake_config)
    monkeypatch.setattr(artifacts, "_service", lambda: fake_service)
    example_imports = FakeExampleImportsRepo()
    monkeypatch.setattr("app.api.content_system_examples._repo", lambda: example_imports)
    monkeypatch.setattr("app.api.content_system_examples.effective_level", _fake_effective_level)
    monkeypatch.setattr(artifacts, "_require_read", _fake_require_level(fake_repo, "read"))

    app.dependency_overrides[service_dep] = lambda: fake_service
    app.dependency_overrides[require_read_dep] = _fake_require_level(fake_repo, "read")
    app.dependency_overrides[artifacts._require_manage] = _fake_require_level(fake_repo, "manage")
    app.dependency_overrides[artifacts._require_owner] = _fake_require_level(fake_repo, "owner")

    monkeypatch.setattr(seeded_app["client"], "example_imports", example_imports, raising=False)
    yield seeded_app["client"]

    app.dependency_overrides.pop(service_dep, None)
    app.dependency_overrides.pop(require_read_dep, None)
    app.dependency_overrides.pop(artifacts._require_manage, None)
    app.dependency_overrides.pop(artifacts._require_owner, None)


@pytest.fixture
def owner_headers(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


@pytest.fixture
def viewer_headers(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['viewer_token']}"}


# ---------------------------------------------------------------------------
# /artifacts
# ---------------------------------------------------------------------------
def test_artifacts_page_renders_and_uses_artifact_noun(web_client, owner_headers):
    r = web_client.get("/artifacts", headers=owner_headers)
    assert r.status_code == 200 and "Artifacts" in r.text
    assert "artifact artifact" not in r.text.lower()


def test_artifacts_page_redirects_when_disabled(web_client, owner_headers, fake_config, monkeypatch):
    fake_config["enabled"] = False
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: fake_config)
    r = web_client.get("/artifacts", headers=owner_headers, follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/"


@pytest.mark.parametrize("place", ["design-systems", "content-systems"])
def test_the_systems_galleries_redirect_to_their_artifacts_tab(web_client, owner_headers, place):
    r = web_client.get(f"/artifacts/{place}?view=mine&q=report", headers=owner_headers, follow_redirects=False)
    assert r.status_code == 308
    assert r.headers["location"] == f"/artifacts?view={place}&q=report"


# ---------------------------------------------------------------------------
# /artifacts/{id}
# ---------------------------------------------------------------------------
def test_artifact_detail_page_redirects_when_disabled(web_client, owner_headers, fake_config, monkeypatch):
    fake_config["enabled"] = False
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: fake_config)
    r = web_client.get("/artifacts/does-not-matter", headers=owner_headers, follow_redirects=False)
    assert r.status_code == 302


def test_artifact_detail_page_404_not_403_for_no_access(
    web_client, viewer_headers, fake_service, fake_repo, monkeypatch
):
    """Existence non-leak (spec §7) — same rule as the REST API."""
    monkeypatch.setitem(spa.GUARDS, "artifacts", lambda: True)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: fake_repo)
    monkeypatch.setattr("app.artifacts.access.effective_level", _fake_effective_level)
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="Private doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="shared",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    r = web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers)
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Design-system parity with the Library (PO review, 2026-09-16)
# ---------------------------------------------------------------------------
def _make_pub(fake_service, title="A doc", actor_id="analyst1"):
    return fake_service.create(
        actor={"id": actor_id},
        title=title,
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )


def _page_context(web_client, pub: dict, headers: dict) -> dict:
    r = web_client.get(f"/api/artifacts/{pub['id']}/page-context", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_human_id_used_for_fixture_sanity(seeded_app):
    """A cheap guard that the fixture's actor id lines up with the seeded
    analyst user — a drift here would make every fake_service.create(...)
    call above silently own its Artifact as the wrong user."""
    assert human_id({"id": "analyst1"}) == "analyst1"


# ---------------------------------------------------------------------------
# Detail-page redesign (PO feedback, 2026-09-22)
# ---------------------------------------------------------------------------


def test_viewer_mode_tells_an_unapproved_author_which_group_grants_it(
    web_client, owner_headers, fake_service, monkeypatch
):
    from src.artifacts.viewer_authors import AUTHORS_GROUP

    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda _uid: False)
    pub = _make_pub(fake_service, "Unapproved doc")
    authors = _page_context(web_client, pub, owner_headers)["data_panel"]["viewer_authors"]
    assert authors["approved"] is False and authors["group"] == AUTHORS_GROUP
    assert authors["group_id"] is None


def test_viewer_mode_confirms_an_approved_author(web_client, owner_headers, fake_service, monkeypatch):
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda _uid: True)
    pub = _make_pub(fake_service, "Approved doc")
    assert _page_context(web_client, pub, owner_headers)["data_panel"]["viewer_authors"]["approved"] is True


def test_cadence_is_a_select_that_keeps_a_non_standard_value(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Cadence doc")
    fake_service.repo.update_settings(pub["id"], refresh_min_interval_s=120)
    panel = _page_context(web_client, pub, owner_headers)["data_panel"]
    choices = {c["seconds"]: c["label"] for c in panel["cadence_choices"]}
    assert {900, 3600, 21600, 86400} <= set(choices)
    assert choices[900] == "Every 15 minutes" and choices[21600] == "Every 6 hours"
    assert panel["settings"]["refresh_min_interval_s"] == 120


# ---------------------------------------------------------------------------
# Readers' watches — the Watch panel and the /me/artifact-watches page
# ---------------------------------------------------------------------------


def test_my_watches_page_redirects_home_while_artifacts_are_off(web_client, viewer_headers, fake_config):
    fake_config["enabled"] = False
    r = web_client.get("/me/artifact-watches", headers=viewer_headers, follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/"


def test_my_watches_page_serves_the_spa_shell(web_client, viewer_headers, monkeypatch):
    monkeypatch.setitem(spa.GUARDS, "artifacts", lambda: True)
    shell = web_client.get("/me/artifact-watches", headers=viewer_headers)
    assert shell.status_code == 200
    assert 'id="agnes-spa"' in shell.text


def test_lifecycle_agent_field_shows_the_agent_slug(web_client, owner_headers, fake_service, fake_repo, monkeypatch):
    """The stored reference is the agent's internal id; the field shows the
    slug a person typed (the API accepts either), falling back to the id
    when the agent can't be resolved."""
    pub = _make_pub(fake_service, "Agent doc")
    fake_repo.update_settings(pub["id"], expiry_reminder_agent_id="agt_internal1")

    class _Agents:
        def get_by_id(self, agent_id, include_managed=False):
            return {"id": agent_id, "slug": "reminder-bot"} if agent_id == "agt_internal1" else None

    monkeypatch.setattr("src.repositories.agents_repo", lambda: _Agents())
    assert _page_context(web_client, pub, owner_headers)["remind_agent_ref"] == "reminder-bot"

    fake_repo.update_settings(pub["id"], expiry_reminder_agent_id="agt_unknown")
    assert _page_context(web_client, pub, owner_headers)["remind_agent_ref"] == "agt_unknown"


# -- Ask Agnes (spec §5.2 / §5.7): the Chat block and the Ask button ----------


class _Agents:
    """Just enough of the agents repo for the picker and the name lookup."""

    def __init__(self, rows):
        self.rows = {r["id"]: r for r in rows}

    def get_by_id(self, agent_id, include_managed=False):
        return self.rows.get(agent_id)

    def list_for_user(self, owner_user_id):
        return [r for r in self.rows.values() if r["owner_user_id"] == owner_user_id]


@pytest.fixture
def chat_on(monkeypatch):
    """The instance switch on, chat startable for the viewer, and two agents
    on the instance — one the owner's, one another editor's."""
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    agents = _Agents(
        [
            {"id": "agt_mine", "owner_user_id": "analyst1", "name": "My Companion", "slug": "my-companion"},
            {"id": "agt_theirs", "owner_user_id": "editor2", "name": "Their Companion", "slug": "their-companion"},
        ]
    )
    monkeypatch.setattr("src.repositories.agents_repo", lambda: agents)
    return agents


def test_chat_block_lists_only_the_viewers_own_agents_plus_none(web_client, owner_headers, fake_service, chat_on):
    pub = _make_pub(fake_service, "Chat doc")
    options = _page_context(web_client, pub, owner_headers)["chat_agent_options"]
    assert options[0] == {"value": "", "label": "None"}
    assert {"value": "agt_mine", "label": "My Companion (my-companion)"} in options
    assert all(o["value"] != "agt_theirs" and "Their Companion" not in o["label"] for o in options)


def test_chat_block_shows_another_editors_pin_without_offering_their_agents(
    web_client, owner_headers, fake_service, chat_on
):
    pub = _make_pub(fake_service, "Pinned doc")
    fake_service.repo.update_settings(pub["id"], chat_enabled=True, chat_agent_id="agt_theirs")
    options = _page_context(web_client, pub, owner_headers)["chat_agent_options"]
    theirs = [o for o in options if o["value"] == "agt_theirs"]
    assert len(theirs) == 1
    assert "Their Companion" in theirs[0]["label"] and "another editor" in theirs[0]["label"]


def test_chat_block_carries_the_suggested_questions_one_per_line(web_client, owner_headers, fake_service, chat_on):
    from src.artifacts.service import CHAT_QUESTION_MAX_CHARS, CHAT_QUESTIONS_MAX

    pub = _make_pub(fake_service, "Questions doc")
    fake_service.repo.update_settings(
        pub["id"], chat_enabled=True, chat_suggested_questions=["Why <b>this</b>?", "How much?"]
    )
    limits = _page_context(web_client, pub, owner_headers)["chat_questions_limits"]
    assert limits == {"max": CHAT_QUESTIONS_MAX, "max_chars": CHAT_QUESTION_MAX_CHARS}
    detail = web_client.get(f"/api/artifacts/{pub['id']}", headers=owner_headers).json()
    assert detail["chat_suggested_questions"] == ["Why <b>this</b>?", "How much?"]


def test_a_reader_gets_the_ask_button_but_no_chat_block(web_client, viewer_headers, fake_service, chat_on):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="Shared doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    fake_service.repo.update_settings(pub["id"], chat_enabled=True, chat_agent_id="agt_mine")
    context = _page_context(web_client, pub, viewer_headers)
    assert context["ask_url"]
    assert not context.get("chat_agent_options")
    detail = web_client.get(f"/api/artifacts/{pub['id']}", headers=viewer_headers)
    assert detail.status_code == 200 and "agt_mine" not in detail.text


# ---------------------------------------------------------------------------
# /artifacts — Watch from the list ("Shared with me", "All I can see")
# ---------------------------------------------------------------------------


def test_artifact_shared_with_includes_a_role_only_group(monkeypatch, fake_repo):
    """A group holding only a Commenter/Editor row in `artifact_grants`, with
    no plain read row in `resource_grants`, still gets a row here — otherwise
    the detail page has nothing to render a Remove button against and the
    owner can never take the grant back (Devin review, PR #2969)."""
    from app.web.artifact_page_state import artifact_shared_with

    monkeypatch.setattr("app.services.library_sharing.current_share_group_ids", lambda *a, **k: set())
    monkeypatch.setattr(
        "src.repositories.user_groups_repo",
        lambda: type("R", (), {"list_all": staticmethod(lambda: [{"id": "grp-admins", "name": "Admins"}])})(),
    )
    fake_repo.set_grant("pub-1", "grp-admins", "manage")

    rows = artifact_shared_with(fake_repo, "pub-1")

    assert rows == [{"id": "grp-admins", "name": "Admins", "level": "manage", "is_everyone": False}]


@pytest.mark.parametrize(
    "path", ["/artifacts/content-systems/data-report", "/artifacts/content-systems/agnes/data-report@1"]
)
def test_content_system_detail_serves_the_spa_shell(web_client, owner_headers, monkeypatch, path):
    monkeypatch.setitem(spa.GUARDS, "artifacts", lambda: True)
    r = web_client.get(path, headers=owner_headers)
    assert r.status_code == 200
    assert 'id="agnes-spa"' in r.text


def test_content_system_detail_unknown_is_404(web_client, owner_headers, monkeypatch):
    monkeypatch.setitem(spa.GUARDS, "artifacts", lambda: True)
    assert web_client.get("/artifacts/content-systems/no-such-thing", headers=owner_headers).status_code == 404


def test_detail_page_share_panel_offers_public_only_while_links_are_allowed(
    web_client, owner_headers, fake_service, fake_config
):
    pub = _make_pub(fake_service, "Private-ish doc")
    assert _page_context(web_client, pub, owner_headers)["public_links"] is True
    fake_config["external_access"] = "deny"
    assert _page_context(web_client, pub, owner_headers)["public_links"] is False
