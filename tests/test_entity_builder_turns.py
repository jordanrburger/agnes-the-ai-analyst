"""What one /skills builder turn is allowed to do.

The server-side half of the entity builder. Its sibling is
``tests/test_agent_builder_turns.py``; the two endpoints are deliberately
close, and the differences tested here are the ones the entities force:

  - it is STATELESS — a Library entity has no row until the author saves it,
    so the draft travels in the request and nothing is read or written;
  - it NEVER applies — there is nothing to apply to, and *Save to Library* is
    the only thing that creates;
  - the patch is PER TYPE — a plugin's contents are an uploaded archive, so
    no conversation may produce a body for one.

The turns run against the scripted stub (``TESTING=1``); the sanitizer tests
call it directly with hostile payloads, which is where the real contract
lives — model output is untrusted input.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.entity_builder import PATCHABLE, _sanitize_patch
from app.auth.jwt import create_access_token

CATS = ["Data", "Reporting"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(e2e_env, shared_app):
    from src.db import get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="author1", email="author@test.com", name="Author")
    conn.close()
    return TestClient(shared_app), create_access_token("author1", "author@test.com")


def _turn(client, **kw):
    c, token = client
    body = {"type": "skill", "message": "a recipe for the weekly revenue report"}
    body.update(kw)
    return c.post("/api/store/entities/builder/turn", json=body, headers=_auth(token))


class TestATurnDrafts:
    def test_a_described_skill_comes_back_drafted(self, client):
        r = _turn(client)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reply"]
        assert body["patch"]["name"]
        assert body["patch"]["body"], "a skill's body is writable"

    def test_it_writes_nothing(self, client):
        """There is no row to write to, and Save to Library is the only thing
        that creates. A turn that persisted would be a back door around it."""
        c, token = client
        before = c.get("/api/store/entities", headers=_auth(token))
        _turn(client)
        after = c.get("/api/store/entities", headers=_auth(token))
        assert before.status_code == after.status_code
        assert before.json() == after.json(), "a turn changed the store"

    def test_an_empty_message_mid_conversation_is_refused(self, client):
        """Empty is only ever the OPENING turn — see the next test. Later it is
        a client bug, and answering it would spend a turn on whitespace."""
        r = _turn(client, message="   ", history=[{"role": "user", "text": "hi"}])
        assert r.status_code == 400
        assert r.json()["detail"]["kind"] == "empty_message"

    def test_an_empty_first_message_opens_the_conversation(self, client):
        """The builder speaks first. Each page used to hardcode an opening
        paragraph, which never failed and also never knew what the first
        question was."""
        r = _turn(client, message="", history=[])
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reply"]
        assert body["engine"] in ("stub", "model")
        assert body["slots"], "an opening turn must report what is still open"
        assert not all(s["known"] for s in body["slots"])

    def test_an_unknown_type_is_refused(self, client):
        r = _turn(client, type="database")
        assert r.status_code == 400
        assert r.json()["detail"]["kind"] == "unknown_type"

    def test_it_needs_a_caller(self, shared_app):
        assert TestClient(shared_app).post(
            "/api/store/entities/builder/turn", json={"type": "skill", "message": "hi"}
        ).status_code in (401, 403)


class TestAPluginsContentsAreNotWritable:
    """A plugin is a .zip the author uploads. A patch that claimed to write
    its contents would silently discard what they attached."""

    def test_body_is_not_patchable_for_a_plugin(self):
        assert "body" not in PATCHABLE["plugin"]
        assert "body" in PATCHABLE["skill"] and "body" in PATCHABLE["agent"]

    def test_a_body_from_the_model_is_dropped(self):
        out = _sanitize_patch(
            {"name": "jira-tools", "body": "## not yours to write"},
            entity_type="plugin",
            categories=CATS,
        )
        assert out == {"name": "jira-tools"}

    def test_the_stub_says_so_rather_than_pretending(self, client):
        r = _turn(client, type="plugin", message="write me a plugin that adds jira commands")
        assert r.status_code == 200, r.text
        body = r.json()
        assert "body" not in body["patch"]
        assert "upload" in body["reply"].lower()


class TestSanitizerIsTheTrustBoundary:
    def test_unknown_fields_are_dropped(self):
        out = _sanitize_patch(
            {"name": "ok", "visibility_status": "approved", "owner_id": "someone-else"},
            entity_type="skill",
            categories=CATS,
        )
        assert out == {"name": "ok"}

    def test_an_invented_category_is_dropped(self):
        """It would be rejected by the store on save, and would meanwhile show
        the author a choice that does not exist."""
        assert _sanitize_patch({"category": "Nonsense"}, entity_type="skill", categories=CATS) == {}
        assert _sanitize_patch({"category": "Data"}, entity_type="skill", categories=CATS) == {"category": "Data"}

    def test_a_non_string_is_dropped(self):
        for value in ({"a": 1}, ["x"], 7, None, True):
            assert _sanitize_patch({"name": value}, entity_type="skill", categories=CATS) == {}

    def test_a_non_dict_patch_is_survivable(self):
        for raw in (None, [], "nope", 3):
            assert _sanitize_patch(raw, entity_type="skill", categories=CATS) == {}

    def test_overlong_values_are_capped_not_refused(self):
        """A too-long field should be trimmed to what the column takes, not
        thrown away — the author still gets the work."""
        out = _sanitize_patch({"name": "x" * 500}, entity_type="skill", categories=CATS)
        assert 0 < len(out["name"]) <= 64

    def test_a_body_is_capped_but_generous(self):
        out = _sanitize_patch({"body": "y" * 100000}, entity_type="skill", categories=CATS)
        assert len(out["body"]) == 40000

    def test_whitespace_only_values_do_not_blank_a_field_silently(self):
        """Trimming is fine; the point is that what comes back is what the
        panel will show."""
        out = _sanitize_patch({"name": "  spaced  "}, entity_type="skill", categories=CATS)
        assert out == {"name": "spaced"}


class TestDegradingWithoutAModel:
    def test_no_credential_answers_503_with_an_actionable_hint(self, client, monkeypatch):
        monkeypatch.setattr("app.api.entity_builder.stub_enabled", lambda: False)
        monkeypatch.setattr(
            "app.api.entity_builder._llm_turn",
            lambda *a, **k: (_ for _ in ()).throw(ValueError("no credential")),
        )
        r = _turn(client)
        assert r.status_code == 503
        detail = r.json()["detail"]
        assert detail["kind"] == "builder_llm_unavailable"
        assert "by hand" in detail["hint"], "the hint must name the working path"

    def test_a_provider_error_is_not_a_500(self, client, monkeypatch):
        monkeypatch.setattr("app.api.entity_builder.stub_enabled", lambda: False)
        monkeypatch.setattr(
            "app.api.entity_builder._llm_turn",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("upstream exploded")),
        )
        r = _turn(client)
        assert r.status_code == 502
        assert r.json()["detail"]["kind"] == "builder_turn_failed"

    def test_a_rejected_credential_says_so_instead_of_try_again(self, client, monkeypatch):
        """The page has to be able to tell an author "this needs an admin"
        apart from "the network hiccuped" — the same 502 for both is what
        made an instance-wide credential failure look like flakiness."""
        from connectors.llm.exceptions import LLMAuthError

        monkeypatch.setattr("app.api.entity_builder.stub_enabled", lambda: False)
        monkeypatch.setattr(
            "app.api.entity_builder._llm_turn",
            lambda *a, **k: (_ for _ in ()).throw(LLMAuthError("permission denied")),
        )
        r = _turn(client)
        assert r.status_code == 502
        detail = r.json()["detail"]
        assert detail["kind"] == "builder_llm_credential_rejected"
        assert "permission denied" in detail["detail"], "the provider's own words reach the operator"

    def test_a_model_that_returns_only_prose_still_answers(self, client, monkeypatch):
        monkeypatch.setattr("app.api.entity_builder.stub_enabled", lambda: False)
        monkeypatch.setattr("app.api.entity_builder._llm_turn", lambda *a, **k: {"reply": "Tell me more."})
        r = _turn(client)
        assert r.status_code == 200
        body = r.json()
        # A reply with no patch is a valid turn; what must not happen is a 500
        # or an invented patch. Asserted field by field rather than as a whole
        # dict so adding a field to the envelope (engine, slots) is not a
        # breaking change for every caller of it.
        assert body["reply"] == "Tell me more."
        assert body["patch"] == {}
        assert body["suggestions"] == []


class TestTheTemplatePreviewAgent:
    """Previewing an agent template runs a real agent with the draft as its
    prompt. That needs a row — and the row must not become clutter."""

    def _preview(self, client, **kw):
        c, token = client
        body = {"name": "Finance reviewer", "body": "You review numbers carefully."}
        body.update(kw)
        return c.post("/api/store/entities/builder/preview-agent", json=body, headers=_auth(token))

    def test_it_returns_a_slug_a_session_can_run_as(self, client):
        r = self._preview(client)
        assert r.status_code == 200, r.text
        assert r.json()["slug"] == "template-preview"

    def test_the_scratch_agent_never_shows_in_the_owners_list(self, client):
        """It is machinery, not something they made. Showing it would be
        showing them a thing they cannot explain and did not create."""
        c, token = client
        self._preview(client)
        # v1 is the only agent list now (/api/agents CRUD deleted, C1.2).
        listed = c.get("/api/v1/agents", headers=_auth(token)).json()
        rows = listed["data"] if isinstance(listed, dict) else listed
        assert all(row.get("slug") != "template-preview" for row in rows), (
            "the scratch preview agent is showing up in /agents"
        )

    def test_previewing_twice_reuses_one_row(self, client):
        """A fixed slug bounds what a browser dying mid-preview can leave
        behind to a single invisible row — which is why there is no delete
        endpoint to race the next preview."""
        first = self._preview(client).json()["id"]
        second = self._preview(client, body="Different prompt entirely.").json()["id"]
        assert first == second

    def test_the_latest_draft_is_what_gets_previewed(self, client):
        c, token = client
        self._preview(client, body="First prompt.")
        self._preview(client, body="Second prompt.")
        from src.repositories import agents_repo

        row = agents_repo().get_by_slug("author1", "template-preview")
        assert row["system_prompt"] == "Second prompt."

    def test_an_empty_body_is_refused(self, client):
        """There is nothing to preview, and a scratch agent with no prompt
        would answer as a bare assistant and flatter the template."""
        r = self._preview(client, body="   ")
        assert r.status_code == 400
        assert r.json()["detail"]["kind"] == "empty_body"

    def test_it_inherits_none_of_the_authors_own_access(self, client):
        """A template carries no data access. A preview that quietly ran with
        the author's would flatter it — someone would install a template that
        worked in the preview and does nothing for them."""
        self._preview(client)
        from src.repositories import agents_repo

        row = agents_repo().get_by_slug("author1", "template-preview")
        assert (row.get("knowledge") or "[]") in ("[]", None)
        assert (row.get("plugins") or "[]") in ("[]", None)

    def test_it_needs_a_caller(self, shared_app):
        assert TestClient(shared_app).post(
            "/api/store/entities/builder/preview-agent", json={"body": "x"}
        ).status_code in (401, 403)


class TestNameAndDescriptionAreDerivedNotAsked:
    """The builder fills name + description on its first substantive turn.

    This class pins the INSTRUCTION, not the behaviour, and says so rather
    than implying more: the behaviour belongs to the model, and every other
    model-path test here fakes `_llm_turn` away — mocking the one thing a
    prompt change acts on would assert nothing at all.

    What the instruction is worth was measured against the live provider
    (Vertex, claude-sonnet-5), same prompt, same schema, first turn on an
    empty panel, three runs each:

        no rule:      body 3/3, name+description 0/3
        first wording: name+description 3/3, but body only 1/3 — the rule
                       replaced the turn's work instead of adding to it, and
                       an author got a filled-in name over an empty body
        final wording: all three present 5/5, body 549-937 chars

    The middle row is why the rule now says "IN ADDITION to the work of the
    turn, never instead of it" and why a second rule states outright that the
    body is the item. Filling `description` also satisfies the `purpose`
    slot's `known` predicate, so the model had structural permission to treat
    identity as the turn's whole output and move on.

    So the pin exists to stop either rule being deleted silently.
    """

    def test_the_system_prompt_orders_them_derived_on_the_first_write(self):
        from app.api.entity_builder import SYSTEM

        # Collapsed, so re-wrapping the paragraph does not fail the pin —
        # the rule is the words, not where the lines happen to break.
        prose = " ".join(SYSTEM.split())

        assert "NAME and DESCRIPTION are always derived, never asked" in prose
        # The additive half. Without it the rule traded the body away.
        assert "IN ADDITION to the work of the turn, never instead of it" in prose
        assert "The BODY is the item" in prose

    def test_both_fields_are_patchable_for_every_markdown_type(self):
        """The rule is only obeyable if the patch can carry them."""
        from app.api.entity_builder import PATCHABLE

        for type_ in ("skill", "agent", "plugin"):
            assert "name" in PATCHABLE[type_]
            assert "description" in PATCHABLE[type_]


def test_discarding_a_draft_leaves_for_the_library():
    """Discard used to re-render the builder over a blank draft.

    An empty form looks the same as a builder that failed to load and answers
    none of "so what now". The Library is the destination rather than a type
    picker because this page HAS no picker any more — Boot answers a bare
    `/skills` with `window.location.replace('/library')`, and `type = null`
    is now only the dead state `render()` keeps to catch a stale `?edit=`,
    which paints a heading and a back link and nothing else. Landing there
    was the first attempt at this fix, and it produced exactly that empty
    page on a live instance.

    Asserted against the template text the way `/library`'s own tier test
    does — the handler is delegated inline JS with no seam to call.
    """
    from pathlib import Path

    page = (Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "skills.html").read_text()
    handler = page.split("t.id === 'sk-discard'", 1)[1].split("\n    }", 1)[0]

    assert "window.location.replace('/library')" in handler, (
        "discard left the author in the builder, or navigated somewhere it can press Back out of"
    )
    # The STATEMENT, not the prose: the comment above it names `type = null`
    # to explain why the handler does not set it.
    assert "type = null;" not in handler, "that state paints a heading and nothing else"
    # The transcript belongs to the discarded draft; carrying it would open
    # the next one mid-conversation about the thing just thrown away.
    assert "convs[type] = []" in handler
    assert "persist()" in handler, "localStorage outlives the navigation, so write before leaving"
