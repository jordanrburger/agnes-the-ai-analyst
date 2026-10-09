from __future__ import annotations

import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHAT_JS = ROOT / "app" / "web" / "static" / "js" / "chat.js"
CHAT_HTML = ROOT / "app" / "web" / "templates" / "chat.html"
AGENTS_HTML = ROOT / "app" / "web" / "templates" / "agents.html"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_system_agent() -> dict:
    from app.auth.system_users import ensure_memory_curator_user
    from src.repositories import agents_repo

    owner = ensure_memory_curator_user()
    existing = agents_repo().get_by_slug(owner["id"], "memory-curator")
    if existing is not None:
        return existing
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner["id"],
        name="Memory Curator",
        slug="memory-curator",
        description="system-owned profile",
        system_prompt="a system policy",
        plugins_mode="selected",
        connections_mode="selected",
        tables_mode="selected",
        memory_mode="selected",
        memory_write_mode="off",
        status="ready",
    )
    return agents_repo().get_by_id(agent_id)


def _make_agent(client, token: str, name: str) -> dict:
    resp = client.post("/api/v1/agents", json={"name": name}, headers=_auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _share(agent_id: str, member: str) -> str:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    grp = user_groups_repo().create(name=f"share-{uuid.uuid4().hex[:8]}", created_by="admin1")
    user_group_members_repo().add_member(member, grp["id"], source="admin", added_by="admin1")
    return resource_grants_repo().create(grp["id"], "agent", agent_id, assigned_by="admin1")


def _revoke(grant_id: str) -> None:
    from src.repositories import resource_grants_repo

    resource_grants_repo().delete(grant_id)


def _runnable(client, token: str) -> list[dict]:
    resp = client.get("/api/v1/agents?runnable=true", headers=_auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _bind(uid: str, agent_slug: str) -> str:
    from app.api.chat import _resolve_agent_id

    return _resolve_agent_id(agent_slug, {"id": uid, "email": f"{uid}@test.com"})


def _refused(uid: str, agent_slug: str) -> dict:
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        _bind(uid, agent_slug)
    detail: dict = exc.value.detail  # type: ignore[assignment]
    return {"status": exc.value.status_code, "kind": detail["kind"]}


class TestCardNavigationBindsTheSharedAgent:
    def test_the_card_address_binds_the_shared_agent_and_the_listing_names_it(self, seeded_app):
        client = seeded_app["client"]
        theirs = _make_agent(client, seeded_app["admin_token"], "Pricing Desk")
        _share(theirs["id"], "analyst1")

        row = next(a for a in _runnable(client, seeded_app["analyst_token"]) if a["id"] == theirs["id"])
        assert row["mine"] is False
        assert row["name"] == "Pricing Desk"
        assert row["slug"] == theirs["id"]

        assert _bind("analyst1", row["slug"]) == theirs["id"]

    def test_a_colliding_own_slug_does_not_capture_the_shared_card(self, seeded_app):
        client = seeded_app["client"]
        mine = _make_agent(client, seeded_app["analyst_token"], "Collide Desk")
        theirs = _make_agent(client, seeded_app["admin_token"], "Collide Desk")
        assert mine["slug"] == theirs["slug"]
        _share(theirs["id"], "analyst1")

        rows = {a["id"]: a for a in _runnable(client, seeded_app["analyst_token"])}
        assert rows[mine["id"]]["slug"] == mine["slug"]
        assert rows[theirs["id"]]["slug"] == theirs["id"]

        assert _bind("analyst1", rows[theirs["id"]]["slug"]) == theirs["id"]
        assert _bind("analyst1", rows[mine["id"]]["slug"]) == mine["id"]


class TestRefusals:
    def test_a_revoked_share_disappears_and_is_refused(self, seeded_app):
        client = seeded_app["client"]
        theirs = _make_agent(client, seeded_app["admin_token"], "Revoked Desk")
        grant_id = _share(theirs["id"], "analyst1")
        _revoke(grant_id)

        assert theirs["id"] not in {a["id"] for a in _runnable(client, seeded_app["analyst_token"])}
        assert _refused("analyst1", theirs["id"]) == {"status": 404, "kind": "agent_not_found"}

    def test_a_deleted_agent_is_refused_the_same_way(self, seeded_app):
        client = seeded_app["client"]
        theirs = _make_agent(client, seeded_app["admin_token"], "Gone Desk")
        _share(theirs["id"], "analyst1")
        assert client.delete(
            f"/api/v1/agents/{theirs['id']}", headers=_auth(seeded_app["admin_token"])
        ).status_code in (
            200,
            204,
        )

        assert _refused("analyst1", theirs["id"]) == {"status": 404, "kind": "agent_not_found"}

    def test_an_ungranted_admin_may_not_run_another_users_agent(self, seeded_app):
        client = seeded_app["client"]
        theirs = _make_agent(client, seeded_app["analyst_token"], "Private Desk")

        assert theirs["id"] not in {a["id"] for a in _runnable(client, seeded_app["admin_token"])}
        assert _refused("admin1", theirs["id"]) == {"status": 404, "kind": "agent_not_found"}


class TestSaveGate:
    def test_a_grantee_cannot_save_a_shared_agent(self, seeded_app):
        client = seeded_app["client"]
        theirs = _make_agent(client, seeded_app["admin_token"], "Readonly Desk")
        _share(theirs["id"], "analyst1")

        resp = client.put(
            f"/api/v1/agents/{theirs['id']}", json={"greeting": "Hello"}, headers=_auth(seeded_app["analyst_token"])
        )
        assert resp.status_code == 404
        card = client.get(f"/api/v1/agents/{theirs['id']}", headers=_auth(seeded_app["analyst_token"])).json()["card"]
        assert card["ownership"]["kind"] == "shared"
        assert card["management"]["edit"]["reason"] == "not_owner"

    def test_an_admin_save_of_a_personal_agent_says_why(self, seeded_app):
        client = seeded_app["client"]
        theirs = _make_agent(client, seeded_app["analyst_token"], "Personal Desk")

        resp = client.put(
            f"/api/v1/agents/{theirs['id']}", json={"greeting": "Hello"}, headers=_auth(seeded_app["admin_token"])
        )
        assert resp.status_code == 403
        assert resp.json()["detail"]["message"] == "Admins may inspect but not modify another user's agent"

    def test_an_admin_still_manages_the_system_agent_but_cannot_run_it(self, seeded_app):
        client = seeded_app["client"]
        agent = _seed_system_agent()

        resp = client.put(
            f"/api/v1/agents/{agent['id']}", json={"role": "Curates memory"}, headers=_auth(seeded_app["admin_token"])
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["card"]["management"]["edit"]["reason"] is None
        assert agent["id"] not in {a["id"] for a in _runnable(client, seeded_app["admin_token"])}


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def _slice(src: str, opener: str, closer: str = "\n}\n") -> str:
    start = src.index(opener)
    return src[start : src.index(closer, start) + len(closer)]


def _run_node(script: str) -> dict:
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


AGENT_ROWS = [
    {"id": "d", "slug": "agnes", "name": "Agnes", "mine": True, "is_default": True, "status": "ready"},
    {"id": "own", "slug": "sales", "name": "Sales", "mine": True, "is_default": False, "status": "ready"},
    {"id": "shr", "slug": "shr", "name": "Pricing Desk", "mine": False, "is_default": False, "status": "ready"},
    {"id": "drf", "slug": "drf", "name": "Half Built", "mine": False, "is_default": False, "status": "draft"},
]


class TestChatIdentity:
    def test_the_shared_agent_resolves_by_id_and_the_picker_is_unchanged(self):
        src = CHAT_JS.read_text(encoding="utf-8")
        script = "\n".join(
            [
                "let _agentsCache = []; let _runnableAgents = []; let _knownAgents = []; let _sharedAgentReachGen = 0; const paths = [];",
                f"async function api(path) {{ paths.push(path); return {{ data: {json.dumps(AGENT_ROWS)} }}; }}",
                _slice(src, "async function _refreshAgents()"),
                _slice(src, "function _agentById(id)"),
                "(async () => {",
                "  await _refreshAgents();",
                "  const shared = _agentById('shr');",
                "  console.log(JSON.stringify({ paths, picker: _agentsCache.map(a => a.id),",
                "    shared: shared && shared.name, draft: (_agentById('drf') || {}).name,",
                "    runnable: _runnableAgents.map(a => a.id) }));",
                "})();",
            ]
        )
        got = _run_node(script)
        assert got["paths"] == ["/api/v1/agents?runnable=true"]
        assert got["picker"] == ["d", "own"]
        assert got["shared"] == "Pricing Desk"
        # a shared draft stays out of the picker lists but identity can find it
        assert got["draft"] == "Half Built"
        assert "drf" not in got["runnable"]

    def _hero(self, agent: dict | None) -> dict:
        src = CHAT_JS.read_text(encoding="utf-8")
        script = "\n".join(
            [
                "const els = {};",
                "function el(id) { return els[id] || (els[id] = { id, textContent: '', hidden: false, dataset: { fallback: 'Default sentence' },",
                "  classList: { remove() {}, add() {} }, placeholder: '' }); }",
                "const $ = (id) => el(id);",
                "const calls = { reach: [], skills: [], starters: null };",
                f"const _selectedAgent = () => ({json.dumps(agent)});",
                "const _reachFor = (slug) => ({ scoped: false, starters: [{ text: 'q-' + slug }], reach: [], state: null });",
                "const _paintReach = (_el, block) => calls.reach.push(block ? 'painted' : 'null');",
                "const _paintSkills = (_el, data) => calls.skills.push(data);",
                "const _syncAgentSelect = () => {};",
                "const _paintSharedAgentLine = () => false;",
                "const _paintTrustLine = () => {};",
                "const _paintPausedComposer = () => {};",
                "const AGENT_CANNOT_REACH_DATA = new Set();",
                "const updateDashboardSuggestions = (_s, starters) => { calls.starters = starters.map(s => s.text); };",
                _slice(src, "function _renderAgentHero("),
                "_renderAgentHero();",
                "calls.desc = els['chat-agent-desc'].textContent;",
                "console.log(JSON.stringify(calls));",
            ]
        )
        return _run_node(script)

    def test_a_shared_agent_shows_its_own_identity_without_invented_reach(self):
        got = self._hero({"id": "shr", "slug": "shr", "name": "Pricing Desk", "role": "Prices things", "mine": False})
        assert got["desc"] == "Prices things"
        assert got["reach"] == []
        assert got["starters"] == []

    def test_an_owned_agent_still_paints_its_reach(self):
        got = self._hero({"id": "own", "slug": "sales", "name": "Sales", "role": "Sells", "mine": True})
        assert got["reach"] == ["painted"]
        assert got["starters"] == ["q-__default__"]


class TestDeepLinkRefusal:
    def _refusal_script(self, err: dict) -> dict:
        src = CHAT_JS.read_text(encoding="utf-8")
        script = "\n".join(
            [
                "const host = { textContent: 'stale', hidden: true, children: [], appendChild(c) { this.children.push(c); } };",
                "const $ = (id) => (id === 'chat-agent-refusal' ? host : null);",
                "const window = {};",
                _slice(src, "const AGENT_REFUSAL_TEXT", "\n"),
                _slice(src, "function _isAgentRefusal(err)"),
                _slice(src, "function _setAgentRefusal(on)"),
                f"const refused = _isAgentRefusal({json.dumps(err)});",
                "if (refused) _setAgentRefusal(true);",
                "const shown = { refused, hidden: host.hidden, text: host.textContent };",
                "_setAgentRefusal(false);",
                "console.log(JSON.stringify({ shown, cleared: { hidden: host.hidden, text: host.textContent } }));",
            ]
        )
        return _run_node(script)

    def test_a_missing_or_unshared_agent_leaves_a_neutral_notice(self):
        got = self._refusal_script({"status": 404, "code": "agent_not_found"})
        assert got["shown"] == {"refused": True, "hidden": False, "text": "Agent unavailable or you lack access."}
        assert got["cleared"] == {"hidden": True, "text": ""}

    def test_a_conversation_cap_is_not_a_refusal(self):
        got = self._refusal_script({"status": 429, "code": "concurrency_cap"})
        assert got["shown"]["refused"] is False

    def test_the_deep_link_uses_the_notice_not_a_toast_and_yields_to_a_session_link(self):
        src = CHAT_JS.read_text(encoding="utf-8")
        block = _slice(src, "  const _agentSlug = _takeAgentSlugFromUrl();", "\n  }\n")
        assert "(_agentSlug || _artifactId) && !currentChatId && !_hadInitialSession" in block
        assert "const refused = !_artifactId && _isAgentRefusal(err);" in block
        assert "if (!refused && !handleExpiredSession(err) && window.appToast)" in block
        assert block.index("_syncAgentIdentity();") < block.index(
            "if (refused && !currentChatId) _setAgentRefusal(true);"
        )

    def _late_catch(self, current_chat_id: str | None) -> dict:
        src = CHAT_JS.read_text(encoding="utf-8")
        block = _slice(src, "  const _agentSlug = _takeAgentSlugFromUrl();", "\n  }\n")
        start = block.index(
            '        .catch((err) => {\n          console.error("chat: could not start a session for this deep link"'
        )
        handler = block[start + len("        .catch(") : block.index("\n        });", start) + len("\n        }")]
        script = "\n".join(
            [
                "const host = { textContent: '', hidden: true, appendChild() {} };",
                "const $ = (id) => (id === 'chat-agent-refusal' ? host : null);",
                "const window = {}; const console = { error() {} };",
                f"let currentChatId = {json.dumps(current_chat_id)}; const _artifactId = null;",
                "const handleExpiredSession = () => false; const showCapabilities = () => {};",
                "const _syncAgentIdentity = () => {}; const requestErrorTone = () => 'error';",
                _slice(src, "const AGENT_REFUSAL_TEXT", "\n"),
                _slice(src, "function _isAgentRefusal(err)"),
                _slice(src, "function _setAgentRefusal(on)"),
                f"({handler})({{ status: 404, code: 'agent_not_found' }});",
                "process.stdout.write(JSON.stringify({ hidden: host.hidden }) + '\\n');",
            ]
        )
        return _run_node(script)

    def test_a_late_refusal_does_not_cover_a_newer_chat(self):
        assert self._late_catch("newer-session") == {"hidden": True}
        assert self._late_catch(None) == {"hidden": False}

    def test_the_page_has_the_refusal_slot(self):
        html = CHAT_HTML.read_text(encoding="utf-8")
        assert re.search(r'<div id="chat-agent-refusal"[^>]*role="status"[^>]*hidden>', html)


def _agents_fn(markup: str, name: str) -> str:
    m = re.search(r"(  function " + name + r"\(.*?\n  \})", markup, re.DOTALL)
    assert m, name
    return m.group(1) + "\n"


def _preview_resolve(markup: str) -> str:
    m = re.search(r"    resolveSlug: (function \(\) \{.*?\n    \}),\n", markup, re.DOTALL)
    assert m
    return m.group(1)


def _card(kind: str, editable: bool) -> dict:
    return {
        "status": "ready",
        "ownership": {"kind": kind, "owner_name": None},
        "management": {"edit": {"available": editable, "reason": None if editable else "not_owner"}},
    }


class TestAgentsPreview:
    def _drive(self, agent: dict, response: dict, edit: dict | None = None) -> dict:
        markup = AGENTS_HTML.read_text(encoding="utf-8")
        found = re.search(r"var EDITABLE = (\[.*?\]);", markup)
        assert found
        editable = found.group(1)
        script = (
            f"var EDITABLE = {editable};\n"
            "var baseline = null, saving = false, isNewAgent = false, lastSaveError = null;\n"
            "var pendingConfigKey = null; const toasts = []; const puts = [];\n"
            "const window = { appToast: (t) => toasts.push(t.msg) };\n"
            f"const a = {json.dumps(agent)};\n"
            "const current = () => a; const syncHeaderState = () => {}; const agentPayload = (x) => x;\n"
            "const preview = { state: { session: null, socket: null } };\n"
            f"global.fetch = (url, init) => {{ puts.push((init && init.method) || 'GET'); return Promise.resolve({json.dumps(response)}).then((r) => "
            "({ ok: r.ok, status: r.status, json: async () => r.body })); };\n"
            + _agents_fn(markup, "cardOf")
            + _agents_fn(markup, "snapshot")
            + _agents_fn(markup, "saveErrorText")
            + _agents_fn(markup, "mayEdit")
            + _agents_fn(markup, "deepCopy")
            + _agents_fn(markup, "runtimeFingerprint")
            + _agents_fn(markup, "saveAgent")
            + "const resolveSlug = "
            + _preview_resolve(markup)
            + ";\n"
            + "(async () => {\n"
            "  baseline = snapshot(a);\n"
            f"  Object.assign(a, {json.dumps(edit or {})});\n"
            "  let slug = null, error = null;\n"
            "  try { slug = await resolveSlug(); } catch (e) { error = e.message; }\n"
            "  const key = pendingConfigKey ? JSON.parse(pendingConfigKey) : null;\n"
            "  console.log(JSON.stringify({ slug, error, puts, toasts, greeting: key && key.greeting }));\n"
            "})();\n"
        )
        return _run_node(script)

    @staticmethod
    def _agent(card: dict, slug: str = "shr") -> dict:
        return {
            "id": "shr",
            "slug": slug,
            "name": "Pricing Desk",
            "role": "",
            "instructions": "i",
            "tone": "concise",
            "greeting": "Hi",
            "knowledge": [],
            "plugins": [],
            "surfaces": {},
            "status": "ready",
            "card": card,
        }

    def test_a_grantee_previews_the_owners_current_configuration_without_a_put(self):
        current = dict(self._agent(_card("shared", False)), greeting="Owner changed this")
        got = self._drive(
            self._agent(_card("shared", False)),
            {"ok": True, "status": 200, "body": current},
            edit={"greeting": "Unsaved hello"},
        )
        assert got["puts"] == ["GET"]
        assert got["slug"] == "shr"
        assert got["error"] is None
        assert got["greeting"] == "Owner changed this"

    def test_a_grantee_preview_that_cannot_load_the_agent_says_why(self):
        got = self._drive(
            self._agent(_card("shared", False)),
            {"ok": False, "status": 404, "body": {"detail": {"code": "agent_not_found", "message": "Agent not found"}}},
        )
        assert got["puts"] == ["GET"]
        assert got["error"] == "The agent could not be loaded, so the preview did not start: Agent not found"

    def test_an_admin_managed_system_agent_is_still_saved_first(self):
        got = self._drive(
            self._agent(_card("shared", True), slug="memory-curator"),
            {"ok": True, "status": 200, "body": {"slug": "memory-curator"}},
            edit={"greeting": "Saved hello"},
        )
        assert got["puts"] == ["PUT"]
        assert got["slug"] == "memory-curator"
        assert got["greeting"] == "Saved hello"

    def test_an_owner_save_failure_carries_the_servers_reason(self):
        got = self._drive(
            self._agent(_card("mine", True), slug="sales"),
            {"ok": False, "status": 409, "body": {"detail": {"code": "x", "message": "<b>Prompt is bound</b>"}}},
        )
        assert got["puts"] == ["PUT"]
        assert got["error"] == (
            "The configuration could not be saved, so the preview did not start: <b>Prompt is bound</b>"
        )
        assert got["toasts"] == ["Could not save: <b>Prompt is bound</b>"]

    def test_save_agent_still_resolves_null_on_failure(self):
        markup = AGENTS_HTML.read_text(encoding="utf-8")
        body = _agents_fn(markup, "saveAgent")
        assert "return null;" in body
        assert "throw new Error(saveErrorText(b, r.status));" in body

    def test_the_preview_error_reaches_the_pane_as_escaped_text(self):
        shell = (ROOT / "app" / "web" / "static" / "js" / "components" / "builder_shell.js").read_text(encoding="utf-8")
        assert "esc(o.err)" in shell
