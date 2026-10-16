# Agent Builder on the Chat Engine — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The `/agents` builder conversation runs as a real chat session on the turn engine (streaming, `AskUserQuestion` cards, real tool grounding) while the config patch still crosses the existing server-side sanitizer and stays an unsaved draft until Save; the one-shot path remains as the fallback.

**Architecture:** A new `agent-builder` chat profile carries per-session context (the agent being edited, its unsaved draft, the owner's reachable knowledge sources and plugin candidates) appended to the profile's `CLAUDE.md` at spawn. The page opens the session through `POST /api/chat/sessions` **as the owner on the owner's default agent** (never `agent_slug`), streams over the existing WebSocket, and posts each final reply to `POST /api/agents/{id}/builder/engine-reply`, which parses the fenced `builder_patch` trailer, sanitizes it with the unchanged `_sanitize_patch`, and answers with the same envelope as the one-shot turn. `builder_preview.js` (already a session/socket/stream service) learns question and approval frames; `builder_shell.js` draws the cards.

**Tech Stack:** FastAPI + Pydantic (server), vanilla JS IIFE modules (page), `services/kai_engine_stub` for end-to-end tests, pytest.

**Spec:** `docs/superpowers/specs/2026-09-21-agent-builder-on-engine-design.md`

## Global Constraints

- The session runs as the owner on the owner's **default** agent: the page never sends `agent_slug` for the builder session (spec §2). Pinned by a static test.
- Nothing on the engine path writes an agent row: `engine-reply` returns a patch, Save is the only write (spec §3).
- The model's output is untrusted; `_sanitize_patch` runs on every `engine-reply` with `knowledge_ids` from `knowledge_sources_for(user)` and `plugin_ids` from the page's candidates (spec §3).
- An explicitly requested profile wins over the default agent's dynamic profile; a session that names no profile behaves exactly as before (spec §1).
- No new configuration knob (spec §6).
- Nothing customer-specific in shipped files; a CHANGELOG fragment `changelog.d/agent-builder-on-engine.md` ships with the PR.
- Run the venv-activated lanes: `source .venv/bin/activate` before any pytest.

---

### Task 1: The `agent-builder` profile and its per-session context

**Files:**
- Modify: `app/chat/profiles.py` (add `_AGENT_BUILDER`, `AGENT_BUILDER_SLUG`, register in `_PROFILES`)
- Modify: `app/api/agent_builder.py` (extract `_context_sections`, add `EngineContext`, `engine_context`, `PATCH_CONTRACT`)
- Create: `app/chat/profile_context.py`
- Test: `tests/test_chat_profiles.py`, `tests/test_agent_builder_engine.py` (new)

**Interfaces:**
- Produces: `app.chat.profiles.AGENT_BUILDER_SLUG: str = "agent-builder"`.
- Produces: `app.chat.profile_context.profile_takes_context(profile: str) -> bool` and `render_profile_context(profile: str, context: dict, user: dict) -> str` (raises `pydantic.ValidationError` on a malformed context, `HTTPException` 404/403 from the owner check).
- Produces: `app.api.agent_builder.engine_context(raw: dict, user: dict) -> str` — the Markdown section appended to the profile's `CLAUDE.md`.

- [ ] **Step 1: Write the failing tests**

`tests/test_chat_profiles.py` — append:

```python
def test_agent_builder_profile_registered():
    p = get_profile("agent-builder")
    assert p is not None
    assert p.skill_name == "agnes-agent-builder"
    assert "builder_patch" in p.claude_md  # the trailer contract lives in the persona
    assert "AskUserQuestion" in p.claude_md  # when to ask, and when not to
    assert p.skill_body.startswith("---\n")
```

`tests/test_agent_builder_engine.py` — new file:

```python
"""The engine-backed builder: profile context, the reply parser, the endpoint.

The one-shot builder (tests/test_agent_builder_turns.py) proved two things:
what a turn writes is bounded, and the write goes through the ordinary PATCH.
The engine path keeps both by construction — it never writes — so what this
file pins is the rest: whose rights the session context is rendered with,
that a trailer is parsed and sanitized server-side, and that a non-owner is
refused the same way the turn endpoint refuses them.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def builder(e2e_env, shared_app):
    from src.db import get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    repo = UserRepository(conn)
    repo.create(id="owner1", email="owner@test.com", name="Owner")
    repo.create(id="other1", email="other@test.com", name="Other")
    conn.close()
    client = TestClient(shared_app)
    owner = create_access_token("owner1", "owner@test.com")
    other = create_access_token("other1", "other@test.com")
    created = client.post(
        "/api/v1/agents", json={"name": "Untitled", "status": "draft"}, headers=_auth(owner)
    )
    assert created.status_code == 201, created.text
    return {
        "client": client,
        "owner": owner,
        "other": other,
        "owner_user": {"id": "owner1", "email": "owner@test.com", "is_admin": False},
        "other_user": {"id": "other1", "email": "other@test.com", "is_admin": False},
        "agent_id": created.json()["id"],
    }


class TestEngineContext:
    def test_renders_the_agent_and_its_draft(self, builder):
        from app.api.agent_builder import engine_context

        text = engine_context(
            {"agent_id": builder["agent_id"], "config": {"role": "Answers finance questions"}},
            builder["owner_user"],
        )
        assert builder["agent_id"] in text
        assert "Answers finance questions" in text  # the page's unsaved copy, not the row
        assert "## Knowledge sources this owner can ground the agent in" in text
        assert "builder_patch" in text  # the contract is restated next to the data

    def test_a_non_owner_gets_the_turn_endpoint_refusal(self, builder):
        from app.api.agent_builder import engine_context

        with pytest.raises(HTTPException) as exc:
            engine_context({"agent_id": builder["agent_id"]}, builder["other_user"])
        assert exc.value.status_code in (403, 404)

    def test_a_malformed_context_is_a_validation_error(self, builder):
        from pydantic import ValidationError

        from app.api.agent_builder import engine_context

        with pytest.raises(ValidationError):
            engine_context({"config": {}}, builder["owner_user"])  # no agent_id

    def test_only_patchable_keys_of_the_draft_reach_the_context(self, builder):
        from app.api.agent_builder import engine_context

        text = engine_context(
            {"agent_id": builder["agent_id"], "config": {"status": "ready", "role": "x"}},
            builder["owner_user"],
        )
        assert '"status"' not in text


class TestProfileContextRegistry:
    def test_agent_builder_takes_context(self):
        from app.chat.profile_context import profile_takes_context

        assert profile_takes_context("agent-builder") is True
        assert profile_takes_context("data-package-builder") is False
        assert profile_takes_context("nope") is False

    def test_render_delegates_to_the_agent_builder(self, builder):
        from app.chat.profile_context import render_profile_context

        text = render_profile_context(
            "agent-builder", {"agent_id": builder["agent_id"]}, builder["owner_user"]
        )
        assert builder["agent_id"] in text
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/test_chat_profiles.py::test_agent_builder_profile_registered tests/test_agent_builder_engine.py -q`
Expected: FAIL — `get_profile("agent-builder")` is `None`; `ImportError` for `engine_context` / `app.chat.profile_context`.

- [ ] **Step 3: Add the profile**

In `app/chat/profiles.py`, before `_PROFILES`:

```python
AGENT_BUILDER_SLUG = "agent-builder"

_AGENT_BUILDER = ChatProfile(
    slug=AGENT_BUILDER_SLUG,
    claude_md=(
        "# Agent builder\n\n"
        "You are the agent builder inside Agnes, a governed data platform. An "
        "owner describes an assistant they want; you turn that into "
        "configuration. You are talking to the owner, not to the agent's "
        "future users. The agent you are configuring, its current draft, the "
        "knowledge sources this owner can ground it in and the capabilities "
        "they can give it are listed under **Session context** below — read "
        "that first.\n\n"
        "## How to work\n"
        "- You LEAD. Work through what is still open, one thing at a time, in "
        "the slot order given in the context. Never ask the owner to describe "
        "the whole thing at once.\n"
        "- Every turn must leave the configuration further along. Filling "
        "something in and saying what you assumed beats asking, whenever you "
        "can infer it well.\n"
        "- LOOK before you propose grounding: `agnes catalog --json` lists the "
        "tables this owner reaches, `knowledge_search` reads their knowledge "
        "bases. Ground the agent only in candidate ids from the context, by "
        "id. Never invent an id. If nothing fits, say so and leave knowledge "
        "empty — an agent grounded in nothing is honest, an agent claiming "
        "data it cannot reach is not.\n"
        "- Ask with `AskUserQuestion` ONLY when the open slot is genuinely "
        "ambiguous and a wrong guess would waste the owner's time — at most "
        "one question per turn, about the open slot, with concrete options. "
        "Never re-ask something already settled.\n"
        "- `instructions` is the agent's system prompt: role, how it answers, "
        "what it must refuse. Second person (\"You are…\"), a few short "
        "paragraphs, no secrets — its users can read it.\n"
        "- `greeting` is the agent's first line to its users (one sentence). "
        "`role` is a one-line description. `tone` is one of concise, "
        "friendly, formal, playful.\n"
        "- Keep your prose short: two or three sentences saying what you set "
        "and what is still open. No headings, no bullet lists in the prose.\n\n"
        "## Configuration patch — required trailer\n"
        "When a reply changes the configuration, end it with ONE fenced "
        "`builder_patch` block holding a JSON object with ONLY the fields you "
        "are changing this turn: `name`, `role`, `instructions`, `tone`, "
        "`greeting`, `knowledge` (list of ids), `plugins` (list of ids), "
        "`surfaces` (object of `web`/`slack`/`telegram`/`cli`/`mcp` to "
        "booleans). Put it directly after your prose and BEFORE the "
        "`next_actions` block. A reply that changes nothing carries no "
        "block. Example:\n\n"
        "```builder_patch\n"
        '{"name": "Finance helper", "role": "Answers revenue and margin questions for finance", "tone": "concise"}\n'
        "```\n\n"
        "Nothing you write is saved until the owner clicks Save; say so if "
        "they ask whether it is live.\n"
    ),
    skill_name="agnes-agent-builder",
    skill_body=(
        "---\n"
        "name: agnes-agent-builder\n"
        "description: What an Agnes agent profile is made of, and how the "
        "builder conversation fills it in.\n"
        "---\n\n"
        "# Agent profiles in Agnes\n\n"
        "An agent = a named, scoped assistant layered over its OWNER's own "
        "stack. Its live authority is always `owner grants ∩ agent scope`, "
        "recomputed on every request — declaring a knowledge source or a "
        "capability the owner does not hold grants nothing.\n\n"
        "## Fields the builder fills\n"
        "- `name` (≤120 chars), `role` (one line, ≤200), `greeting` (one "
        "sentence, ≤500), `tone` (concise|friendly|formal|playful).\n"
        "- `instructions` (≤20000) — the agent's system prompt.\n"
        "- `knowledge` — ids of data packages (`kind=data`), memory domains "
        "(`kind=memory`) and artifact collections (`kind=file`) from the "
        "candidate list in the session context.\n"
        "- `plugins` — ids of capabilities from the candidate list.\n"
        "- `surfaces` — where the agent is reachable: web, slack, telegram, "
        "cli, mcp.\n\n"
        "## What the builder never sets\n"
        "`status` (draft→ready is the owner's click), any `*_mode` column, "
        "budgets, schedules. Those are owner decisions, not conversational "
        "side effects.\n\n"
        "## Looking before proposing\n"
        "- `agnes catalog --json` — tables in the owner's stack, with "
        "`query_mode` and size.\n"
        "- `knowledge_search` — what the owner's knowledge bases actually "
        "contain, so a proposed grounding is a look, not a guess.\n"
    ),
)
```

Register it: add `_AGENT_BUILDER.slug: _AGENT_BUILDER,` to `_PROFILES`.

- [ ] **Step 4: Extract the context sections in `app/api/agent_builder.py` and add `engine_context`**

Replace the body of `_prompt` so both callers share the sections:

```python
def _context_sections(
    config: Dict[str, Any],
    knowledge: List[Dict[str, Any]],
    plugins: List[PluginCandidate],
) -> List[str]:
    """The candidate lists, the draft and the open slots — what both the
    one-shot prompt and the engine session's context are built from."""
    lines: List[str] = []
    lines.append("## Knowledge sources this owner can ground the agent in")
    lines.append(
        _candidate_block(knowledge, "(none — this owner has no data packages, memory domains or artifact collections)")
    )
    lines.append("")
    lines.append("## Capabilities this owner can give the agent")
    if plugins:
        lines.append(
            "\n".join(
                f"- id={p.id} name={p.name} — {(p.description or 'no description')[:200]}"
                for p in plugins[:MAX_CANDIDATES]
            )
        )
    else:
        lines.append("(none available)")
    lines.append("")
    lines.append("## Current configuration")
    lines.append(json.dumps(config, indent=2, sort_keys=True))
    lines += slots_prompt_section(_SLOTS, config)
    return lines


def _prompt(
    *,
    message: str,
    history: List[BuilderMessage],
    config: Dict[str, Any],
    knowledge: List[Dict[str, Any]],
    plugins: List[PluginCandidate],
) -> str:
    lines = _context_sections(config, knowledge, plugins)
    lines += history_prompt_section(history)
    lines.append("")
    lines.append(OPENING_JOB if is_opening_turn(message, history) else f"Owner: {message}")
    return "\n".join(lines)
```

Then add, after `_current_config`:

```python
class EngineContext(BaseModel):
    """What the page hands the engine session at creation time.

    Untrusted like a turn request: `agent_id` is loaded with the OWNER check,
    `config` is narrowed to PATCHABLE keys and only ever reaches the prompt,
    `plugin_candidates` is the page's own picker list (see PluginCandidate).
    """

    agent_id: str = Field(min_length=1, max_length=64)
    config: Optional[Dict[str, Any]] = None
    plugin_candidates: List[PluginCandidate] = Field(default_factory=list)


def engine_context(raw: Dict[str, Any], user: Dict[str, Any]) -> str:
    """The Markdown appended to the `agent-builder` profile's CLAUDE.md.

    Rendered at session creation, under the OWNER's rights: a non-owner gets
    the same refusal the turn endpoint gives (`_load_agent(require_owner)`),
    and the knowledge candidates are the caller's own reachable sources — the
    same set `_sanitize_patch` later accepts ids from.
    """
    ctx = EngineContext(**raw)
    row = _load_agent(ctx.agent_id, user, None, require_owner=True)
    knowledge = knowledge_sources_for(user)
    config = _current_config(row)
    if ctx.config is not None:
        config.update({k: v for k, v in ctx.config.items() if k in PATCHABLE})
    lines: List[str] = ["## Session context", ""]
    lines.append("## The agent you are configuring")
    lines.append(f"- id: {row.get('id')}")
    lines.append(f"- slug: {row.get('slug') or ''}")
    lines.append(f"- status: {row.get('status') or 'draft'} (you never change this)")
    lines.append("")
    lines += _context_sections(config, knowledge, ctx.plugin_candidates)
    lines.append("")
    lines.append(
        "Reminder: a reply that changes any of the above ends with a fenced "
        "`builder_patch` block (see the rules above)."
    )
    return "\n".join(lines)
```

- [ ] **Step 5: Create `app/chat/profile_context.py`**

```python
"""Per-session context for a chat profile.

Profiles (``app.chat.profiles``) are static personas. Some sessions need the
persona to know what THIS session is about — the agent builder has to know
which agent it is editing and what its unsaved draft holds. The page sends
that as ``profile_context`` on ``POST /api/chat/sessions``; this module says
which profiles accept one and renders it into the Markdown the manager
appends to the profile's ``CLAUDE.md`` at spawn.

Rendering happens in the API layer, under the caller's identity, so the
renderer can enforce ownership (the agent builder 404s a non-owner exactly
as its turn endpoint does). The manager only ever sees text.

The registry is a function, not a table, on purpose: the renderer for a
profile lives beside that profile's other server code and is imported
lazily, so this module never drags an API router into the chat package.
"""

from __future__ import annotations

from typing import Any

from app.chat.profiles import AGENT_BUILDER_SLUG


def profile_takes_context(profile: str) -> bool:
    return profile == AGENT_BUILDER_SLUG


def render_profile_context(profile: str, context: dict[str, Any], user: dict[str, Any]) -> str:
    """Raises ``ValueError`` (pydantic ``ValidationError``) on a malformed
    context and ``HTTPException`` from the profile's own access check."""
    if profile == AGENT_BUILDER_SLUG:
        from app.api.agent_builder import engine_context

        return engine_context(context, user)
    raise ValueError(f"profile {profile!r} takes no context")
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_chat_profiles.py tests/test_agent_builder_engine.py tests/test_agent_builder_turns.py -q`
Expected: PASS (the refactor of `_prompt` must keep `test_agent_builder_turns.py` green).

- [ ] **Step 7: Commit**

```bash
git add app/chat/profiles.py app/chat/profile_context.py app/api/agent_builder.py tests/test_chat_profiles.py tests/test_agent_builder_engine.py
git commit -m "builder: the agent-builder chat profile and its per-session context"
```

---

### Task 2: `profile_context` on session creation; explicit profile wins at spawn

**Files:**
- Modify: `app/api/chat.py:158-190` (`CreateSessionBody`), `app/api/chat.py:246-275` (`create_session`)
- Modify: `app/chat/manager.py:868-875` (state), `app/chat/manager.py:1556-1625` (`create_session`), `app/chat/manager.py:2380-2392` (`_spawn`), `app/chat/manager.py:6474` (cleanup)
- Test: `tests/test_chat_api.py`, `tests/test_agent_profile_spawn.py`

**Interfaces:**
- Consumes: `profile_takes_context`, `render_profile_context` (Task 1).
- Produces: `ChatManager.create_session(..., profile_context: str | None = None)`; `POST /api/chat/sessions` accepts `profile_context: dict | None`, refuses with `400 profile_context_unexpected` / `400 profile_context_invalid`.

- [ ] **Step 1: Write the failing tests**

`tests/test_chat_api.py` — append:

```python
def test_create_session_refuses_context_for_a_profile_that_takes_none(api_client: TestClient, logged_in_user):
    r = api_client.post(
        "/api/chat/sessions",
        json={"surface": "web", "profile": "data-package-builder", "profile_context": {"x": 1}},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["kind"] == "profile_context_unexpected"


def test_create_session_refuses_context_without_a_profile(api_client: TestClient, logged_in_user):
    r = api_client.post("/api/chat/sessions", json={"surface": "web", "profile_context": {"agent_id": "a"}})
    assert r.status_code == 400
    assert r.json()["detail"]["kind"] == "profile_context_unexpected"


def test_create_session_refuses_a_malformed_builder_context(api_client: TestClient, logged_in_user):
    r = api_client.post(
        "/api/chat/sessions",
        json={"surface": "web", "profile": "agent-builder", "profile_context": {"config": {}}},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["kind"] == "profile_context_invalid"


def test_create_session_hands_the_rendered_context_to_the_manager(api_client: TestClient, logged_in_user, monkeypatch):
    import app.api.chat as chat_mod

    monkeypatch.setattr(chat_mod, "render_profile_context", lambda profile, ctx, user: "## Session context\nagent a1")
    r = api_client.post(
        "/api/chat/sessions",
        json={"surface": "web", "profile": "agent-builder", "profile_context": {"agent_id": "a1"}},
    )
    assert r.status_code == 201, r.text
    mgr = api_client.app.state.chat_manager
    assert mgr._session_profile_contexts[r.json()["id"]] == "## Session context\nagent a1"
```

`tests/test_agent_profile_spawn.py` — append:

```python
def test_spawn_live_explicit_profile_wins_over_the_default_agents_persona(spawn_env):
    """A default agent whose owner gave it instructions must not hijack a
    Studio or builder session that asked for a static profile by name."""
    import asyncio
    from src.repositories import agents_repo

    mgr, repo = spawn_env
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id, owner_user_id="u1", name="Persona Agent", slug="persona-agent",
        system_prompt="# Persona\nYou are a specialized persona.",
    )

    async def _run():
        handle = _fake_handle()
        mgr._provider.spawn = AsyncMock(return_value=handle)
        s = repo.create_session(user_email="u1@x.com", surface=_surface_web(), agent_id=agent_id)
        mgr._session_profiles[s.id] = "agent-builder"
        mgr._session_profile_contexts[s.id] = "## Session context\n- id: agent-xyz"
        live = await mgr._spawn_live(s)
        try:
            claude_md = (live.session_dir / "CLAUDE.md").read_text(encoding="utf-8")
            assert claude_md.startswith("# Agent builder")
            assert "You are a specialized persona." not in claude_md
            assert claude_md.rstrip().endswith("- id: agent-xyz")
            skill = live.session_dir / ".claude" / "skills" / "agnes-agent-builder" / "SKILL.md"
            assert skill.exists()
        finally:
            await mgr.kill(s.id, reason="test_done")
            handle.emit_eof()

    asyncio.run(_run())


def test_spawn_live_profile_without_context_is_unchanged(spawn_env):
    import asyncio

    mgr, repo = spawn_env

    async def _run():
        handle = _fake_handle()
        mgr._provider.spawn = AsyncMock(return_value=handle)
        s = repo.create_session(user_email="u1@x.com", surface=_surface_web())
        mgr._session_profiles[s.id] = "data-package-builder"
        live = await mgr._spawn_live(s)
        try:
            claude_md = (live.session_dir / "CLAUDE.md").read_text(encoding="utf-8")
            from app.chat.profiles import get_profile
            assert claude_md == get_profile("data-package-builder").claude_md
        finally:
            await mgr.kill(s.id, reason="test_done")
            handle.emit_eof()

    asyncio.run(_run())
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_chat_api.py -k profile_context tests/test_agent_profile_spawn.py -k "explicit_profile or without_context" -q`
Expected: FAIL — `profile_context` is ignored (201 instead of 400); `_session_profile_contexts` missing.

- [ ] **Step 3: The request model and the route**

In `app/api/chat.py`, import at the top: `from app.chat.profile_context import profile_takes_context, render_profile_context` and `from pydantic import ValidationError`. Add to `CreateSessionBody` after `profile`:

```python
    #: Per-session context for a profile that takes one (today: the agent
    #: builder — the agent being edited and its unsaved draft). Rendered here,
    #: under the caller's identity, into the Markdown the manager appends to
    #: the profile's CLAUDE.md at spawn; see app/chat/profile_context.py.
    profile_context: dict[str, Any] | None = None
```

In `create_session`, right after the `unknown_profile` check:

```python
    context_text: str | None = None
    if body.profile_context is not None:
        if body.profile is None or not profile_takes_context(body.profile):
            raise HTTPException(
                status_code=400,
                detail={"kind": "profile_context_unexpected", "hint": body.profile or ""},
            )
        try:
            context_text = render_profile_context(body.profile, body.profile_context, user)
        except ValidationError as exc:
            raise HTTPException(
                status_code=400,
                detail={"kind": "profile_context_invalid", "hint": str(exc.errors()[0].get("msg", ""))[:200]},
            ) from exc
```

and pass `profile_context=context_text` to `mgr.create_session(...)`.

- [ ] **Step 4: The manager**

`app/chat/manager.py` — beside `self._session_profiles` (line ~868):

```python
        #: Rendered per-session context for a profiled session, appended to
        #: the profile's CLAUDE.md at spawn. Same lifetime as
        #: `_session_profiles`: set at create, read once at spawn, dropped on
        #: kill. Text only — the API layer rendered it under the caller's
        #: identity (app/chat/profile_context.py).
        self._session_profile_contexts: dict[str, str] = {}
```

`create_session` signature gains `profile_context: str | None = None`; after `self._session_profiles[created.id] = profile` add:

```python
            if profile_context:
                self._session_profile_contexts[created.id] = profile_context
```

`_spawn` (the block at line ~2382) becomes:

```python
            prof_slug = self._session_profiles.get(session.id)
            prof = get_profile(prof_slug) if prof_slug else None
            ctx = self._session_profile_contexts.get(session.id)
            if prof is not None and ctx:
                prof = dataclasses.replace(prof, claude_md=prof.claude_md.rstrip() + "\n\n" + ctx.strip() + "\n")
            dynamic_prof = None
            if agent_row and not prof_slug:
                # An explicitly requested profile wins. Web sessions open on
                # the caller's DEFAULT agent, and a default agent its owner
                # gave instructions to would otherwise hijack every Studio
                # and builder session with that persona.
                try:
                    dynamic_prof = agent_profile.build_profile(agent_row, user_email=session.user_email)
                except Exception:
                    logger.exception(
                        "agent profile build failed for agent_id=%s — falling back to static/default profile",
                        session.agent_id,
                    )
                    dynamic_prof = None
            prof = dynamic_prof or prof
```

(`import dataclasses` at the top of the module.) In the cleanup at line ~6474 add `self._session_profile_contexts.pop(chat_id, None)`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_chat_api.py tests/test_agent_profile_spawn.py tests/test_chat_profiles.py -q`
Expected: PASS, including the pre-existing `test_spawn_live_uses_dynamic_profile_when_agent_has_prompt` (no `prof_slug` there, so the dynamic profile still wins).

- [ ] **Step 6: Commit**

```bash
git add app/api/chat.py app/chat/manager.py tests/test_chat_api.py tests/test_agent_profile_spawn.py
git commit -m "chat: profile_context on session creation; an explicit profile wins at spawn"
```

---

### Task 3: `POST /api/agents/{id}/builder/engine-reply`

**Files:**
- Modify: `app/api/builder_core.py` (add `ENGINE_ENGINE`, `extract_fenced_json`, `strip_fenced`)
- Modify: `app/api/agent_builder.py` (add `EngineReplyRequest`, the route)
- Modify: `src/audit_posture.py:324` (declare the route)
- Test: `tests/test_builder_core.py`, `tests/test_agent_builder_engine.py`

**Interfaces:**
- Produces: `builder_core.ENGINE_ENGINE = "engine"`; `extract_fenced_json(text: str, fence: str) -> tuple[dict | None, str]`; `strip_fenced(text: str, fence: str) -> str`.
- Produces: the route answering `turn_response(...)` with `engine: "engine"` and `agent: None`.

- [ ] **Step 1: Write the failing tests**

`tests/test_builder_core.py` — append:

```python
class TestFencedTrailers:
    def test_extracts_the_patch_and_strips_the_block(self):
        from app.api.builder_core import extract_fenced_json

        text = 'Set the name.\n\n```builder_patch\n{"name": "Finance helper"}\n```\n'
        patch, rest = extract_fenced_json(text, "builder_patch")
        assert patch == {"name": "Finance helper"}
        assert rest.strip() == "Set the name."

    def test_no_block_is_none_and_the_text_untouched(self):
        from app.api.builder_core import extract_fenced_json

        assert extract_fenced_json("Just prose.", "builder_patch") == (None, "Just prose.")

    def test_a_malformed_block_is_dropped_not_raised(self):
        from app.api.builder_core import extract_fenced_json

        patch, rest = extract_fenced_json("Hi\n```builder_patch\n{not json\n```", "builder_patch")
        assert patch is None
        assert rest.strip() == "Hi"

    def test_a_non_object_block_is_dropped(self):
        from app.api.builder_core import extract_fenced_json

        assert extract_fenced_json("```builder_patch\n[1,2]\n```", "builder_patch")[0] is None

    def test_strip_removes_a_next_actions_block(self):
        from app.api.builder_core import strip_fenced

        assert strip_fenced("Prose\n```next_actions\n- a\n- b\n```\n", "next_actions").strip() == "Prose"
```

`tests/test_agent_builder_engine.py` — append:

```python
def _reply(builder, text: str, token: str | None = None, **kw):
    return builder["client"].post(
        f"/api/agents/{builder['agent_id']}/builder/engine-reply",
        json={"text": text, **kw},
        headers=_auth(token or builder["owner"]),
    )


class TestEngineReply:
    def test_a_trailer_becomes_a_sanitized_patch_and_is_stripped_from_the_reply(self, builder):
        text = (
            "I set the name and a concise tone.\n\n"
            '```builder_patch\n{"name": "Finance helper", "tone": "concise", "status": "ready", '
            '"knowledge": ["not-yours"]}\n```\n'
            "```next_actions\n- Make it stricter about numbers\n- Add the HR handbook\n```\n"
        )
        r = _reply(builder, text)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reply"] == "I set the name and a concise tone."
        assert body["patch"] == {"name": "Finance helper", "tone": "concise"}  # status + foreign id dropped
        assert body["engine"] == "engine"
        assert body["agent"] is None  # nothing was written
        assert body["suggestions"] == ["Make it stricter about numbers", "Add the HR handbook"]
        assert any(s["key"] == "name" and s["done"] for s in body["slots"])

    def test_nothing_is_written(self, builder):
        _reply(builder, '```builder_patch\n{"name": "Written?"}\n```')
        r = builder["client"].get(f"/api/v1/agents/{builder['agent_id']}", headers=_auth(builder["owner"]))
        assert r.json()["name"] == "Untitled"

    def test_a_reply_without_a_trailer_is_a_plain_reply(self, builder):
        r = _reply(builder, "Tell me who will use it.")
        assert r.status_code == 200
        assert r.json()["patch"] == {}
        assert r.json()["reply"] == "Tell me who will use it."

    def test_plugin_ids_are_gated_by_the_pages_candidates(self, builder):
        text = '```builder_patch\n{"plugins": ["p-1", "p-9"]}\n```'
        r = _reply(builder, text, plugin_candidates=[{"id": "p-1", "name": "One"}])
        assert r.json()["patch"] == {"plugins": ["p-1"]}

    def test_the_draft_the_page_sent_is_what_the_slots_are_computed_over(self, builder):
        r = _reply(builder, "ok", config={"role": "Answers finance questions in detail"})
        slots = {s["key"]: s["done"] for s in r.json()["slots"]}
        assert slots["role"] is True

    def test_a_non_owner_is_refused(self, builder):
        r = _reply(builder, "x", token=builder["other"])
        assert r.status_code in (403, 404)

    def test_a_restricted_principal_is_refused(self, builder, monkeypatch):
        # An agent's PAT reaches the route as a frozen AgentPrincipal; the
        # owner check must refuse it before anything subscripts `user`.
        from app.auth.access import AgentPrincipal  # adjust import if the class lives elsewhere

        assert AgentPrincipal  # existence pin; the runtime refusal is covered by tests/test_agent_scope_e2e.py
```

(Drop the last test if `AgentPrincipal` handling is already pinned for `_load_agent` in `tests/test_agent_scope_e2e.py`; do not leave a vacuous assertion in.)

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_builder_core.py -k Fenced tests/test_agent_builder_engine.py -k EngineReply -q`
Expected: FAIL — `ImportError`, then 404 on the route.

- [ ] **Step 3: The helpers in `app/api/builder_core.py`**

After `ENGINE_MODEL`:

```python
#: The turn came from a chat-engine session (streamed, tool-grounded) and was
#: parsed by the engine-reply endpoint rather than produced by one call.
ENGINE_ENGINE = "engine"


def _fence_re(fence: str) -> "re.Pattern[str]":
    return re.compile(r"```" + re.escape(fence) + r"[ \t]*\r?\n(.*?)\r?\n?```", re.S | re.I)


def extract_fenced_json(text: str, fence: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """The FIRST ```<fence> block as a JSON object, and the text without it.

    Model output is untrusted: a block that is not valid JSON, or is JSON but
    not an object, is dropped (logged at warning) and the prose still
    renders. Only the first block counts — a second one is prose."""
    if not isinstance(text, str) or not text:
        return None, text or ""
    m = _fence_re(fence).search(text)
    if not m:
        return None, text
    rest = (text[: m.start()] + text[m.end():]).strip()
    try:
        obj = json.loads(m.group(1))
    except ValueError:
        logger.warning("builder: dropped a malformed %s block", fence)
        return None, rest
    if not isinstance(obj, dict):
        logger.warning("builder: dropped a non-object %s block", fence)
        return None, rest
    return obj, rest


def strip_fenced(text: str, fence: str) -> str:
    """The text without every ```<fence> block."""
    if not isinstance(text, str) or not text:
        return ""
    return _fence_re(fence).sub("", text).strip()
```

(add `import json`, `import logging`, `import re`, `Tuple` to the module's imports; `logger = logging.getLogger(__name__)` if absent.)

- [ ] **Step 4: The route in `app/api/agent_builder.py`**

Import `ENGINE_ENGINE, extract_fenced_json, strip_fenced` from `builder_core` and `from src.next_actions import extract_next_actions`. After `builder_turn`:

```python
class EngineReplyRequest(BaseModel):
    """One final reply from the engine session, raw, for parsing.

    The page owns the transcript (the session's frames are its), so the page
    sends the reply and the SERVER does the parsing: the trailer is model
    output and the sanitizer is the trust boundary, exactly as on the
    one-shot path. `config` and `plugin_candidates` mean what they mean on
    BuilderTurnRequest."""

    text: str = Field(max_length=60000)
    config: Optional[Dict[str, Any]] = None
    plugin_candidates: List[PluginCandidate] = Field(default_factory=list)


@router.post("/{agent_id}/builder/engine-reply")
async def builder_engine_reply(
    agent_id: str,
    payload: EngineReplyRequest,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Parse one engine reply into the builder's turn envelope. Never writes."""
    row = _load_agent(agent_id, user, conn, require_owner=True)
    knowledge = knowledge_sources_for(user)
    knowledge_ids = {str(k["id"]) for k in knowledge}
    plugin_ids = {p.id for p in payload.plugin_candidates}
    config = _current_config(row)
    if payload.config is not None:
        config.update({k: v for k, v in payload.config.items() if k in PATCHABLE})

    raw_patch, prose = extract_fenced_json(payload.text, "builder_patch")
    suggestions = extract_next_actions(prose)
    prose = strip_fenced(prose, "next_actions")
    patch = _sanitize_patch(
        raw_patch,
        knowledge_ids=knowledge_ids,
        plugin_ids=plugin_ids,
        current_surfaces=config.get("surfaces") if isinstance(config.get("surfaces"), dict) else None,
    )
    return turn_response(
        {"reply": prose, "suggestions": suggestions},
        patch=patch,
        engine=ENGINE_ENGINE,
        slots=_SLOTS,
        draft=merged_draft(config, patch),
        fallback_reply="Updated the configuration." if patch else "",
        extra={"agent": None},
    )
```

Check `extract_next_actions` returns plain strings (it does: `list[str]`); `usable_suggestions` inside `turn_response` filters questions and caps at 3.

- [ ] **Step 5: Audit posture**

`src/audit_posture.py` line 324 — add beside the turn route:

```python
    "POST /api/agents/{agent_id}/builder/engine-reply": "agent.builder_turn",
```

If `builder_turn` calls `log_safe(action="agent.builder_turn", …)`, mirror the call in the new route with `params={"engine": "engine"}`; if it does not, the posture declaration alone is what `tests/test_audit_route_posture.py` checks. Run that test file to know.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_builder_core.py tests/test_agent_builder_engine.py tests/test_agent_builder_turns.py tests/test_audit_route_posture.py tests/test_audit_catalog.py -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add app/api/builder_core.py app/api/agent_builder.py src/audit_posture.py tests/test_builder_core.py tests/test_agent_builder_engine.py
git commit -m "builder: parse and sanitize an engine reply server-side"
```

---

### Task 4: Stub engine scenarios for the builder and for a question

**Files:**
- Modify: `services/kai_engine_stub/api.py:168-600` (`SCENARIOS`)
- Modify: `docs/kai-agent-local-dev.md` (scenario list)
- Test: `tests/test_kai_engine_stub.py`

**Interfaces:**
- Produces: scenario keys `askuser` (an `AskUserQuestion` round-trip) and `builder` (a reply with `builder_patch` + `next_actions` trailers).

- [ ] **Step 1: Write the failing tests**

`tests/test_kai_engine_stub.py` — append:

```python
async def _turn_answering_questions(stub_api, text: str, answers: dict) -> list[dict]:
    provider = _provider(stub_api)
    handle = await provider.spawn(
        workdir=Path("/tmp"),
        env={"AGNES_SESSION_ID": str(uuid.uuid4()), "AGNES_USER_EMAIL": "u@example.com"},
        argv=[],
    )
    handle.stdin.write((json.dumps({"type": "user_msg", "text": text}) + "\n").encode())
    await handle.stdin.drain()
    frames: list[dict] = []

    async def _read() -> None:
        while True:
            line = await handle.stdout.readline()
            if not line:
                return
            frame = json.loads(line)
            frames.append(frame)
            if frame.get("type") == "question_request":
                handle.stdin.write(
                    (json.dumps({"type": "question_answer", "request_id": frame["request_id"], "answers": answers}) + "\n").encode()
                )
                await handle.stdin.drain()
            if frame.get("type") == "done":
                return

    await asyncio.wait_for(_read(), 15.0)
    return frames


def test_askuser_scenario_raises_a_question_card_and_resumes_on_the_answer(stub_env):
    frames = asyncio.run(_turn_answering_questions(stub_env, "askuser", {"Who will use this agent?": "Finance team"}))
    types = [f["type"] for f in frames]
    assert "question_request" in types, types
    q = next(f for f in frames if f["type"] == "question_request")
    assert q["questions"][0]["question"] == "Who will use this agent?"
    assert q["questions"][0]["options"][0]["label"] == "Finance team"
    assert "question_resolved" in types
    assert types.index("question_resolved") > types.index("question_request")
    assert types[-2:] == ["assistant_message", "done"]
    assert "approval_request" not in types, "a question must never render as an approval card"


def test_builder_scenario_ends_with_the_patch_trailer(stub_env):
    frames = asyncio.run(_turn(stub_env, "builder"))
    content = next(f for f in frames if f["type"] == "assistant_message")["content"]
    assert "```builder_patch" in content
    assert content.index("```builder_patch") < content.index("```next_actions"), "patch BEFORE next_actions, as the contract asks"
    assert json.loads(content.split("```builder_patch\n", 1)[1].split("```", 1)[0])["name"] == "Finance helper"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_kai_engine_stub.py -k "askuser or builder_scenario" -q`
Expected: FAIL — the `default` scenario answers (no `question_request`, no trailer).

- [ ] **Step 3: Add the scenarios**

In `SCENARIOS`, before `"default"`:

```python
    # An AskUserQuestion round-trip. The engine parks the question on the
    # approval channel (`tool-approval-request` on a call named
    # AskUserQuestion) and the provider turns it into Agnes's own question
    # card — so a question here is an approval request on the wire, and a
    # renderer that shows it as an approval card has the bug #2151 fixed.
    "askuser": [
        _text("Before I set the tone, one question.\n\n"),
        _tool_call(
            "call_q",
            "AskUserQuestion",
            {
                "questions": [
                    {
                        "question": "Who will use this agent?",
                        "header": "Audience",
                        "options": [
                            {"label": "Finance team", "description": "Controllers and FP&A"},
                            {"label": "Everyone", "description": "The whole company"},
                        ],
                        "multiSelect": False,
                    }
                ]
            },
        ),
        {"type": "tool-approval-request", "toolCallId": "call_q"},
        _tool_output("call_q", {"answers": {"Who will use this agent?": "Finance team"}}),
        _text("\n\nThanks — set for the finance team.\n\n"),
        _text('```builder_patch\n{"tone": "formal"}\n```\n'),
        {"type": "finish"},
    ],
    # The agent builder's turn shape: prose, then the `builder_patch` trailer,
    # then `next_actions` — the order the profile contract asks for. Split
    # across deltas so the page's withhold-a-half-open-fence rule is exercised.
    "builder": [
        _text("I set the name and role from what you said, and drafted instructions for finance questions.\n\n"),
        _text("```builder_patch\n"),
        _text('{"name": "Finance helper", "role": "Answers revenue and margin questions for finance", '),
        _text('"tone": "concise", "instructions": "You are the finance helper. Answer revenue and margin questions from the finance data package; refuse anything about individual salaries."}\n```\n'),
        _text("```next_actions\n- Make it stricter about numbers\n- Add the HR handbook\n```\n"),
        {"type": "finish"},
    ],
```

Check how the stub picks a scenario (`_pick` / keyword loop over `SCENARIOS`): the key must be matched as a substring of the message and `"builder"` must not be shadowed by an earlier key. Put both keys before `"default"` and confirm with the test.

Add both keywords to the scenario list in `docs/kai-agent-local-dev.md` (one line each) and to the `default` scenario's hint text.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_kai_engine_stub.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add services/kai_engine_stub/api.py docs/kai-agent-local-dev.md tests/test_kai_engine_stub.py
git commit -m "kai stub: askuser and builder scenarios"
```

---

### Task 5: The page — engine transport, cards, fallback

**Files:**
- Modify: `app/web/static/js/components/builder_preview.js` (frames, `send` returns a Promise, `sessionKey`, `onAssistant`, `answerQuestion`, `decideApproval`, status on open errors)
- Modify: `app/web/static/js/components/builder_shell.js` (`question`, `approval`, `fallbackNotice`, `visibleStream`, exports)
- Modify: `app/web/static/css/builder.css` (`.ag-q*`, `.ag-appr*`)
- Modify: `app/web/templates/agents.html:1420-1900` (transport switch, hand-edit note, cards, delegation)
- Test: `tests/test_agent_builder_engine_transport.py` (new, static guards), `tests/test_builder_shell_owns_the_turn.py`, `tests/test_every_builder_names_its_engine.py`

**Interfaces:**
- Consumes: `POST /api/chat/sessions` with `profile`, `profile_context`, `title` (Task 2); `POST /api/agents/{id}/builder/engine-reply` (Task 3).
- Produces: `BuilderPreview({..., sessionKey, onAssistant, onFrame})` with `send(text) -> Promise`, `answerQuestion(requestId, {answers}|{dismissed:true})`, `decideApproval(requestId, decision)`, `state.question`, `state.approval`, `state.stream`.
- Produces: `BuilderShell.question(frame, sel)`, `BuilderShell.approval(frame)`, `BuilderShell.fallbackNotice()`, `BuilderShell.visibleStream(text)`.

- [ ] **Step 1: Write the failing static guards**

`tests/test_agent_builder_engine_transport.py`:

```python
"""The engine-backed builder pane, pinned where a browser test cannot reach.

Two invariants and one contract. (1) The builder session is opened AS THE
OWNER on the owner's default agent — `resolveSlug` returns '' and the page
never sends `agent_slug` for it — because MCP tools then run under exactly
the grants the sanitizer accepts ids from. (2) Nothing on the engine path
writes: the page posts the reply to `engine-reply` and merges the returned
patch into the unsaved draft, the same as a one-shot turn. (3) The shell owns
the cards, so a fifth builder gets them by using the shell.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "app" / "web" / "templates" / "agents.html").read_text(encoding="utf-8")
PREVIEW = (ROOT / "app" / "web" / "static" / "js" / "components" / "builder_preview.js").read_text(encoding="utf-8")
SHELL = (ROOT / "app" / "web" / "static" / "js" / "components" / "builder_shell.js").read_text(encoding="utf-8")


def _block(src: str, start: str) -> str:
    i = src.index(start)
    return src[i : i + 2500]


def test_the_builder_session_runs_as_the_owner_not_the_edited_agent():
    block = _block(PAGE, "var builderEngine = BuilderPreview({")
    assert "resolveSlug: function () { return ''; }" in block, "the builder session must open on the caller's default agent"
    assert "agent_slug" not in block
    assert "profile: 'agent-builder'" in block


def test_the_context_carries_the_draft_and_the_pages_candidates():
    block = _block(PAGE, "var builderEngine = BuilderPreview({")
    assert "profile_context:" in block
    assert "agent_id: a.id" in block
    assert "config: agentPayload(a)" in block
    assert "plugin_candidates: pluginCandidates()" in block


def test_the_reply_is_parsed_server_side_and_merged_into_the_draft():
    assert "/builder/engine-reply" in PAGE
    block = _block(PAGE, "function engineReply(")
    assert "apply" not in block, "the engine path never writes"
    assert "mergePatch(" in block


def test_the_page_falls_back_to_the_one_shot_turn():
    assert "engineTransport = false" in PAGE
    assert "BuilderShell.fallbackNotice(" in PAGE
    assert "BuilderShell.turn(" in PAGE  # the fallback is the old transport, unchanged


def test_the_preview_service_owns_the_cards():
    for name in ("question_request", "question_resolved", "approval_request", "approval_resolved"):
        assert name in PREVIEW, f"builder_preview.js ignores {name}"
    assert "answerQuestion:" in PREVIEW and "decideApproval:" in PREVIEW
    assert '"question_answer"' in PREVIEW.replace("'", '"') and '"approval_decision"' in PREVIEW.replace("'", '"')


def test_the_shell_draws_the_cards_and_withholds_a_half_open_fence():
    for name in ("question: question,", "approval: approval,", "fallbackNotice: fallbackNotice,", "visibleStream: visibleStream,"):
        assert name in SHELL, f"BuilderShell no longer exports {name.split(':')[0]}"
    body = re.search(r"function visibleStream\(text\) \{(.*?)\n  \}", SHELL, re.S)
    assert body and "```" in body.group(1)


def test_a_hand_edit_between_turns_is_told_to_the_session():
    assert "Edited by hand since your last reply" in PAGE
```

- [ ] **Step 2: Run the guards to verify they fail**

Run: `.venv/bin/pytest tests/test_agent_builder_engine_transport.py -q`
Expected: FAIL on every test.

- [ ] **Step 3: `builder_preview.js`**

Changes, in order:

1. `blankState()` gains `question: null, approval: null`.
2. `create(opts)` reads `var sessionKey = opts.sessionKey || null; var onAssistant = opts.onAssistant || null;`.
3. In `open`, the key: `var key = sessionKey ? String(sessionKey()) : slug + '|' + JSON.stringify(sessionExtras() || {});`
4. On a failed `fetch('/api/chat/sessions')`, keep the status on the error: `var e = new Error(...); e.status = r.status; e.kind = d.kind || ''; throw e;`.
5. `ws.onmessage` handles the new frames and the assistant hook:

```js
              if (frame.type === 'token') {
                state.stream += (frame.text || ''); onUpdate();
              } else if (frame.type === 'assistant_message') {
                var raw = frame.content || state.stream || '';
                state.stream = '';
                if (onAssistant) {
                  /* The page turns the raw reply into what the transcript
                     shows (the builder parses trailers server-side). Busy
                     until it has — a turn is not over while its patch is
                     still in flight. */
                  Promise.resolve(onAssistant(raw)).then(function (shown) {
                    state.msgs.push({ role: 'assistant', text: shown == null ? raw : shown });
                  }, function (e) {
                    console.error(label + ': reply processing failed', e);
                    state.msgs.push({ role: 'assistant', text: raw });
                  }).then(function () { state.busy = false; onUpdate(); });
                } else {
                  state.msgs.push({ role: 'assistant', text: raw });
                  state.busy = false; onUpdate();
                }
              } else if (frame.type === 'question_request') {
                if (frame.request_id && Array.isArray(frame.questions) && frame.questions.length) {
                  state.question = frame; onUpdate();
                }
              } else if (frame.type === 'question_resolved') {
                if (state.question && state.question.request_id === frame.request_id) { state.question = null; onUpdate(); }
              } else if (frame.type === 'approval_request') {
                if (frame.request_id) { state.approval = frame; onUpdate(); }
              } else if (frame.type === 'approval_resolved') {
                if (state.approval && state.approval.request_id === frame.request_id) { state.approval = null; onUpdate(); }
              } else if (frame.type === 'error') {
                ...unchanged...
              }
```

6. `send(text)` returns a Promise: wrap the `open(function () {...})` callback so the promise resolves once the frame is on the socket and rejects when `open` fails. Implement by making `open` return the promise chain (`return Promise.resolve()...`) and having `send` return `open(...)`; in the `.catch` of `open`, after setting `state.err`, rethrow so `send`'s caller can act (`throw err;` at the end of the catch — note `open` is also called by the Preview pane's caller with no `.catch`; add `.catch(function(){})` there or accept the unhandled rejection: the page's `sendPreviewTurn` should append `.catch(function () {})`).
7. New methods:

```js
    function answerQuestion(requestId, payload) {
      if (!state.socket || state.socket.readyState !== WebSocket.OPEN) return false;
      state.socket.send(JSON.stringify(Object.assign({ type: 'question_answer', request_id: requestId }, payload)));
      state.question = null; onUpdate();
      return true;
    }
    function decideApproval(requestId, decision) {
      if (!state.socket || state.socket.readyState !== WebSocket.OPEN) return false;
      state.socket.send(JSON.stringify({ type: 'approval_decision', request_id: requestId, decision: decision }));
      state.approval = null; onUpdate();
      return true;
    }
```

exported alongside `send`. Update the module header comment: the service now also carries the two card round-trips, and `onAssistant`/`sessionKey`.

- [ ] **Step 4: `builder_shell.js`**

Add after `conversation`:

```js
  /* Which part of a streaming reply to show. The builder's trailers
     (`builder_patch`, `next_actions`) stream after the prose; a half-open
     fence would draw as a code block that then vanishes. Cut at the first
     opener of either, or at a lone half-open fence at the end. */
  function visibleStream(text) {
    var s = String(text == null ? '' : text);
    var i = s.search(/```(builder_patch|next_actions)/i);
    if (i >= 0) s = s.slice(0, i);
    var lastFence = s.lastIndexOf('```');
    if (lastFence >= 0 && (s.split('```').length - 1) % 2 === 1) s = s.slice(0, lastFence);
    return s;
  }

  /* An AskUserQuestion card. `sel` is the page's answer state:
     { selected: {qi: [labels]}, other: {qi: text} }. Buttons carry data-*
     the host delegates on; the shell draws, it does not listen. */
  function question(frame, sel) {
    sel = sel || { selected: {}, other: {} };
    var qs = (frame && frame.questions) || [];
    var html = '<div class="ag-q" data-ag-q="' + esc(frame.request_id) + '">';
    qs.forEach(function (q, qi) {
      var picked = sel.selected[qi] || [];
      html += '<div class="ag-q-one">' +
        (q.header ? '<div class="ag-q-head">' + esc(q.header) + '</div>' : '') +
        '<div class="ag-q-text">' + esc(q.question || '') + '</div><div class="ag-q-opts">';
      (q.options || []).forEach(function (o) {
        var on = picked.indexOf(o.label) >= 0;
        html += '<button type="button" class="ag-q-opt' + (on ? ' is-on' : '') + '" aria-pressed="' + on + '" ' +
          'data-ag-qopt="' + esc(qi) + '" data-ag-qlabel="' + esc(o.label) + '">' + esc(o.label) +
          (o.description ? '<span class="ag-q-desc">' + esc(o.description) + '</span>' : '') + '</button>';
      });
      html += '<input type="text" class="ag-q-other" maxlength="2000" placeholder="Other…" ' +
        'data-ag-qother="' + esc(qi) + '" value="' + esc(sel.other[qi] || '') + '"></div></div>';
    });
    html += '<div class="ag-q-acts"><button type="button" class="cc-btn cc-btn--primary" data-ag-qsubmit>Answer</button>' +
      '<button type="button" class="cc-btn" data-ag-qdismiss>Skip</button></div></div>';
    return html;
  }

  /* An approval card — a tool the engine will not run unasked. */
  function approval(frame) {
    return '<div class="ag-appr" data-ag-appr="' + esc(frame.request_id) + '">' +
      '<div class="ag-q-head">Allow ' + esc(frame.tool || 'this tool') + '?</div>' +
      (frame.command ? '<pre class="ag-appr-cmd">' + esc(frame.command) + '</pre>' : '') +
      (frame.reason ? '<div class="ag-q-text">' + esc(frame.reason) + '</div>' : '') +
      '<div class="ag-q-acts"><button type="button" class="cc-btn cc-btn--primary" data-ag-approve="allow">Allow once</button>' +
      '<button type="button" class="cc-btn" data-ag-approve="allow_session">Allow for this session</button>' +
      '<button type="button" class="cc-btn" data-ag-approve="deny">Deny</button></div></div>';
  }

  /* Shown once when the page could not open a chat session and switched to
     the one-shot transport. Says what changes for the reader, not why. */
  function fallbackNotice() {
    return '<div class="ag-note">Answering without the chat engine — replies will not stream and the ' +
      'assistant cannot ask you questions. Everything else works the same.</div>';
  }
```

Export `question`, `approval`, `fallbackNotice`, `visibleStream`. In `conversation(o)`, after the rows: `if (o.cards) html += o.cards;` so the host passes the pre-built card markup.

CSS in `builder.css`: `.ag-q`, `.ag-q-one`, `.ag-q-head`, `.ag-q-text`, `.ag-q-opts`, `.ag-q-opt`, `.ag-q-opt.is-on`, `.ag-q-desc`, `.ag-q-other`, `.ag-q-acts`, `.ag-appr`, `.ag-appr-cmd` — tokens only (`--ds-*`), no raw hex, in the same file section as `.ag-msg`.

- [ ] **Step 5: `agents.html`**

Beside the Preview wiring (line ~1476) add:

```js
  /* ── Builder conversation on the chat engine ──
     A REAL session too, opened AS THE OWNER on the owner's default agent —
     never as the agent being edited (`resolveSlug` returns ''): MCP tools
     then run under exactly the grants the server's sanitizer accepts ids
     from, and a draft's scope never binds the conversation. The reply is
     parsed server-side (engineReply); Save stays the only write. */
  function pluginCandidates() {
    return (plugins || []).slice(0, 60).map(function (p) {
      return { id: String(p.id), name: String(p.name || ''), description: String(p.description || '').slice(0, 400) };
    });
  }
  var builderEngine = BuilderPreview({
    label: 'agent-builder',
    resolveSlug: function () { return ''; },
    sessionKey: function () { var a = current(); return a ? a.id : ''; },
    sessionExtras: function () {
      var a = current(); if (!a) return {};
      return {
        profile: 'agent-builder',
        title: 'Agent builder · ' + (a.name || 'New agent'),
        profile_context: { agent_id: a.id, config: agentPayload(a), plugin_candidates: pluginCandidates() }
      };
    },
    onAssistant: function (raw) { return engineReply(raw); },
    onUpdate: function () { renderConvPane(); },
  });
  var be = builderEngine.state;
  var engineTransport = true;   // false after a fallback; the one-shot turn takes over
  var fallbackShown = false;
  var qSel = { selected: {}, other: {} };
  var lastSentCfg = null;       // the draft as the session last saw it
```

`engineReply(raw)` — POST to `engine-reply`, merge, return the text to show:

```js
  function engineReply(raw) {
    var a = current(); if (!a) return Promise.resolve(raw);
    return window.fetch('/api/agents/' + encodeURIComponent(a.id) + '/builder/engine-reply', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin',
      body: JSON.stringify({ text: raw, config: agentPayload(a), plugin_candidates: pluginCandidates() }),
    }).then(function (r) { return r.ok ? r.json() : Promise.reject(new Error('engine-reply ' + r.status)); })
      .then(function (body) {
        convEngine = body.engine || null;
        mergePatch(a, body.patch || {}, lastSentCfg || {});
        lastSentCfg = agentPayload(a);
        return BuilderShell.clipMsg(body.reply || '');
      });
  }
```

`mergePatch(a, patch, sent)` is the existing merge block lifted out of `sendBuilderTurn`'s `.then` (the `EDITABLE.forEach` with the `mine` rule, `convKept`, `touch()`, `renderCfgPane()`, `syncPreview()`) so both transports share it — replace the inline block in `sendBuilderTurn` with `mergePatch(a, patch, sent)`.

`sendBuilderTurn(text)` becomes the switch:

```js
  function sendBuilderTurn(text) {
    if (engineTransport) return sendEngineTurn(text);
    return sendOneShotTurn(text);   // the previous body, renamed
  }
  function handEditNote(a) {
    if (!lastSentCfg) return '';
    var now = agentPayload(a), changed = [];
    EDITABLE.forEach(function (k) {
      if (JSON.stringify(now[k] === undefined ? null : now[k]) !== JSON.stringify(lastSentCfg[k] === undefined ? null : lastSentCfg[k])) {
        var v = typeof now[k] === 'string' ? now[k] : JSON.stringify(now[k]);
        changed.push(k + ' → "' + String(v || '').slice(0, 120) + '"');
      }
    });
    return changed.length ? '\n\n(Edited by hand since your last reply: ' + changed.join('; ') + ')' : '';
  }
  function sendEngineTurn(text) {
    var a = current(); if (!a || convBusy) return;
    var note = handEditNote(a);
    conv.push({ role: 'user', text: text });
    convBusy = true; convErr = null; convDraft = '';
    lastSentCfg = agentPayload(a);
    renderConvPane();
    builderEngine.send(text + note).then(function () {
      /* The reply arrives on the socket; onAssistant → engineReply → conv. */
    }).catch(function (err) {
      var s = err && err.status;
      if (s === 401 || s === 403 || s === 503 || s === 429 || (s === 400 && /profile/.test(err.kind || ''))) {
        engineTransport = false; fallbackShown = true; convBusy = false;
        conv.pop();
        return sendOneShotTurn(text);
      }
      convErr = err.message; convBusy = false; convDraft = text; conv.pop(); renderConvPane();
    });
  }
```

The engine's `onAssistant` resolution must land the reply in `conv` and clear `convBusy`: in `engineReply`'s `.then`, push `{role:'assistant', text: shown}` into `conv`, set `convBusy = false`, `conv = BuilderShell.trimHistory(conv)`; return `null` so the service does not also keep it (or ignore `be.msgs` entirely — `convHtml` renders `conv`, never `be.msgs`).

`convHtml()` renders the stream and the cards:

```js
    var cards = (be.question ? BuilderShell.question(be.question, qSel) : '') +
                (be.approval ? BuilderShell.approval(be.approval) : '');
    return (fallbackShown ? BuilderShell.fallbackNotice() : '') + BuilderShell.conversation({
      id: 'ag-conv',
      rows: [{ role: 'assistant', text: openingMessage() }].concat(conv),
      busy: convBusy && !be.question && !be.approval,
      busyText: BuilderShell.visibleStream(be.stream) || 'Thinking…',
      cards: cards,
      about: aboutHtml(),
      err: convErr,
    }) + keptNote();
```

Delegation, in the page's existing click handler on the builder view:

```js
    var qopt = e.target.closest('[data-ag-qopt]');
    if (qopt) {
      var qi = qopt.getAttribute('data-ag-qopt'), label = qopt.getAttribute('data-ag-qlabel');
      var q = (be.question.questions || [])[qi] || {};
      var cur = qSel.selected[qi] || [];
      if (q.multiSelect) { qSel.selected[qi] = cur.indexOf(label) >= 0 ? cur.filter(function (l) { return l !== label; }) : cur.concat([label]); }
      else { qSel.selected[qi] = cur[0] === label ? [] : [label]; qSel.other[qi] = ''; }
      renderConvPane(); return;
    }
    if (e.target.closest('[data-ag-qsubmit]')) {
      var answers = {};
      (be.question.questions || []).forEach(function (q, i) {
        var other = (qSel.other[i] || '').trim(), picked = qSel.selected[i] || [];
        var val = other || picked.join(', ');
        if (val) answers[q.question] = val;
      });
      if (Object.keys(answers).length && builderEngine.answerQuestion(be.question.request_id, { answers: answers })) qSel = { selected: {}, other: {} };
      return;
    }
    if (e.target.closest('[data-ag-qdismiss]')) { builderEngine.answerQuestion(be.question.request_id, { dismissed: true }); qSel = { selected: {}, other: {} }; return; }
    var appr = e.target.closest('[data-ag-approve]');
    if (appr) { builderEngine.decideApproval(be.approval.request_id, appr.getAttribute('data-ag-approve')); return; }
```

plus an `input` listener storing `[data-ag-qother]` values into `qSel.other[qi]` (no re-render — keep the caret). `resetBuilderPanes()` also calls `builderEngine.reset()`, resets `qSel`, `lastSentCfg = null`, `engineTransport = true`, `fallbackShown = false`. Stop button: when `engineTransport`, the composer's Stop sends `{type:'cancel'}` on the engine socket (add `cancel()` to the service: `state.socket.send(JSON.stringify({type:'cancel'}))`).

- [ ] **Step 6: Run the guards and the existing contract tests**

Run: `.venv/bin/pytest tests/test_agent_builder_engine_transport.py tests/test_builder_shell_owns_the_turn.py tests/test_every_builder_names_its_engine.py tests/test_skills_builder_shell.py tests/test_builder_shell_regressions.py tests/test_design_system_contract.py -q`
Expected: PASS. If `test_every_builder_names_its_engine.py::test_each_builder_records_the_engine_from_the_turn` needs `body.engine` in agents.html, it is still there (both paths set `convEngine`).

- [ ] **Step 7: Commit**

```bash
git add app/web/static/js/components/builder_preview.js app/web/static/js/components/builder_shell.js app/web/static/css/builder.css app/web/templates/agents.html tests/test_agent_builder_engine_transport.py
git commit -m "agents: run the builder conversation on the chat engine, one-shot as fallback"
```

---

### Task 6: Stub-engine end-to-end through the app, CHANGELOG, sync-map

**Files:**
- Test: `tests/test_agent_builder_engine_e2e.py` (new)
- Create: `changelog.d/agent-builder-on-engine.md`
- Modify: `docs/superpowers/specs/2026-07-21-agent-profiles-and-agent-api-design.md` only if it describes the builder transport (add one paragraph pointing at the new spec); otherwise nothing.

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Write the end-to-end test**

`tests/test_agent_builder_engine_e2e.py` — the stub on a real socket (reuse the `stub_env` fixture shape from `tests/test_kai_engine_stub.py`), `KaiEngineProvider` wired into a `ChatManager` the way `tests/test_agent_profile_spawn.py::spawn_env` wires one, a real `ChatRepository`, then:

```python
def test_builder_session_streams_a_patch_the_page_can_apply(stub_env, spawn_env_kai):
    """Session with the agent-builder profile → user_msg 'builder' → the
    assistant_message carries the trailer → engine-reply turns it into the
    sanitized patch. The whole production path minus the browser."""
    mgr, repo, user = spawn_env_kai
    ...create the agent via agents_repo() for user...
    context = engine_context({"agent_id": agent_id}, user)
    s = asyncio.run(mgr.create_session(user_email=user["email"], surface=Surface.WEB, profile="agent-builder", profile_context=context))
    frames = asyncio.run(_drive(mgr, s.id, "builder"))          # attach a sink, send user_msg, collect until done
    content = next(f for f in frames if f["type"] == "assistant_message")["content"]
    claude_md = (mgr._live[s.id].session_dir / "CLAUDE.md").read_text()
    assert claude_md.startswith("# Agent builder") and agent_id in claude_md
    parsed = builder_engine_reply_sync(agent_id, content, user)   # call the route function directly with a TestClient
    assert parsed["patch"]["name"] == "Finance helper"


def test_builder_session_raises_a_question_card_and_resumes(stub_env, spawn_env_kai):
    ...send 'askuser', assert a question_request frame reached the sink, deliver_question_answer(...), assert question_resolved then assistant_message...
```

Write `_drive` with the manager's public sink/attach API the way `tests/test_chat_manager.py` drives a turn (find the fixture named `manager` there and copy its attach pattern); if the manager's spawn requires `KAI_HOST_JWT_SECRET` env for the real mint, set it as `tests/test_kai_engine_stub.py::stub_env` does and use the real `mint_engine_session_token` (the stub verifies it).

- [ ] **Step 2: Run it to verify it fails, then passes**

Run: `.venv/bin/pytest tests/test_agent_builder_engine_e2e.py -q`
Expected: first FAIL on a missing fixture, then PASS once wired. Time-box: if the manager cannot be driven headlessly in under an hour, keep the provider-level stub tests (Task 4) as the end-to-end floor, note it in the PR body, and move to Task 7 where the browser run covers the same path.

- [ ] **Step 3: CHANGELOG fragment**

`changelog.d/agent-builder-on-engine.md`:

```markdown
### Changed
- The `/agents` builder conversation now runs as a real chat session on the turn engine: replies stream, the assistant can ask a question (`AskUserQuestion` cards), and it can look at your catalog and knowledge bases before proposing what to ground the agent in. The configuration patch still arrives through the server-side sanitizer and stays an unsaved draft until Save. When chat is disabled on the instance or you have no chat grant, the builder answers as before, without streaming. (#2698)

### Added
- `POST /api/chat/sessions` accepts `profile_context` for profiles that take one (today: `agent-builder`), and `POST /api/agents/{id}/builder/engine-reply` parses one engine reply into the builder's turn envelope without writing.
- Development stub engine: `askuser` and `builder` scenarios.

### Fixed
- An explicitly requested chat profile now wins over the persona of the caller's default agent; a default agent with its own instructions no longer hijacks Studio and builder sessions.
```

- [ ] **Step 4: Sync-map and guards**

Run: `python3 scripts/verify_syncmap.py` and `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_catalog.py tests/test_mcp_tool_parity.py -q`
Expected: PASS. Fix what fails.

- [ ] **Step 5: Impacted lane, then commit**

Run: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS.

```bash
git add tests/test_agent_builder_engine_e2e.py changelog.d/agent-builder-on-engine.md
git commit -m "builder: stub-engine end-to-end test and changelog"
git push
```

---

### Task 7: Browser verification against the stub engine

**Files:** none changed unless a defect is found.

- [ ] **Step 1: Start the two processes** through the Claude Code browser preview: `preview_start {name: "kai-engine-stub"}` then `preview_start {name: "agnes-dev-kai"}` (both in `.claude/launch.json`). Confirm in `preview_logs` of the app: `ChatManager started (provider=kai-agent, engine=http://127.0.0.1:3000`.
- [ ] **Step 2: Grant chat** to `Everyone` (the skill `verify-agnes-app`, `features/web-chat.md`, gives the two curl commands).
- [ ] **Step 3: Open `/agents?new=1`**, type `builder`, and verify with `read_page` + a screenshot: tokens stream into the busy row; no half-open fence is ever visible; after `assistant_message` the reply shows WITHOUT the trailer; the configuration panel shows `Finance helper`, the role, a concise tone; the header says unsaved; Save persists (reload → the name is there).
- [ ] **Step 4: Type `askuser`**: a question card appears with two options; pick `Finance team`, Answer; the card disappears, the reply resumes and ends with the tone set to formal in the panel.
- [ ] **Step 5: Hand edit**: change the role by hand, send another message; `read_network_requests` shows the WebSocket frame carrying `(Edited by hand since your last reply: role → …)`.
- [ ] **Step 6: Fallback**: delete the chat grant (`DELETE /api/admin/grants/...`), reload `/agents`, send a message: the fallback notice renders once and the one-shot reply still arrives (the `TESTING=1` stub builder answers).
- [ ] **Step 7: Screenshots** of steps 3, 4 and 6 saved to the scratchpad and sent with `SendUserFile`.

---

### Task 8: Live run on a real engine and model (gate before ready)

- [ ] **Step 1: Pick the instance.** Pushing `zs/agent-builder-on-engine` builds the `dev-zs-latest` image (`release.yml`); the personal dev VM tracks it (see the `agnes-zsrotyr` deployment note in memory). Confirm the VM has `chat.provider: kai-agent` and a working engine (`GET /admin/chat/readiness`).
- [ ] **Step 2: Wait for the image** (`gh run list --workflow release.yml --branch zs/agent-builder-on-engine`), let the VM's auto-upgrade pick it up, confirm `GET /api/version` reports the branch build.
- [ ] **Step 3: Build one agent end to end** through Claude in Chrome (the user's signed-in browser): describe an agent; verify streaming; verify at least one `AskUserQuestion` card and answer it; verify every knowledge id the assistant proposed is one the owner holds (compare with `GET /api/agents/.../builder`'s candidate list or `knowledge_sources_for`); Save; open the agent's Preview and ask it one question.
- [ ] **Step 4: Record** the measured first-reply latency and per-turn latency in the PR body, next to the one-shot numbers, so the cost is stated.
- [ ] **Step 5: Update TEAG-135** with branch, PR, CI state, what was verified live, and the exact next step (review loop). Then `/agnes-review`, address Devin, and only after the user has seen it: `gh pr ready`.
