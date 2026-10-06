# "What Agnes remembers about you" page (`/me/memories`) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A signed-in person can see, add, edit, remove, restore and delete the notes their default agent keeps about them, and turn note-taking off for themselves, on one page.

**Architecture:** A React page in the `/me/*` family that is a client of the existing `/api/v1/agents/{id}/memories` routes, plus three API additions: owner-created notes (`POST` on the collection), editing an active note (`PATCH {action: "edit", content}`) and restoring a removed one (`PATCH {action: "restore"}`). The per-person on/off is the default agent's existing `memory_write_mode` (`propose` ↔ `off`), which the chat already honours (`app/chat/user_memory.py::composer_state`, `memory_on_for`), so no new storage. The page is reached from the account menu and is behind the `chat_user_memory` switch.

**Tech Stack:** FastAPI + Pydantic, Postgres/DuckDB repository pair, Typer CLI, React + TanStack Router/Query + `@keboola/design` patterns, vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-09-30-chat-user-memory-on-engine-design.md` §5 (and §1 for the per-person setting).

## Global Constraints

- No comments in added or changed code, in any language; the why goes in the PR description (`CLAUDE.md` → *No comments in code*). FastAPI route docstrings and Typer command docstrings are allowed (they are runtime text).
- New app-state work is Postgres-first, but `agent_memories` is an existing frozen DuckDB↔PG pair: a new repository method lands on BOTH `src/repositories/agent_memories.py` and `agent_memories_pg.py` in the same task, with a cross-engine contract test (`tests/db_pg/test_agent_memories_contract.py`).
- Writes require `require_session_token` and the agent's owner (`_load_agent(..., require_owner=True)`), exactly like the existing PATCH/DELETE; no auth change.
- Copy (page): title "What Agnes remembers about you"; lead "Notes are used at the start of every conversation. Only you can see them."; groups **Waiting for you**, **Active**, **Removed**; footer "N notes · X of 24 000 characters used. When the limit is reached, the oldest notes stop being loaded." Setting label "Remember things about me".
- Guard: the page and its menu entry exist only when `app.chat.user_memory.chat_user_memory_available()` is true.
- User-visible change → `changelog.d/` fragment, `app/user_docs/chat-memory.md` update, web-guide skill update (`app/initial_workspace_default/.claude/skills/agnes-web-guide/references/user-pages.md`).
- A new REST route → CLI command, `_EXEMPT` MCP classification (reuse `_AGENT_MEMORY_ADMIN_REASON`), `docs/api-reference.md`, audit posture, PG smoke entry (`KNOWN_UNTESTED` with the existing memory routes is acceptable), OpenAPI snapshot + `web/src/api/schema.d.ts` regenerated together.

## Review Focus

- A note restored while a newer note that replaced it is active → refused with `409 memory_superseded`, never two active notes for one preference (Task 1 test `test_pg_restore_refuses_a_note_whose_replacement_is_active`).
- Editing an active note to empty or oversized text → `400 empty_content` / `413 memory_too_large`, the stored text unchanged (Task 2 test).
- An owner-created note bypasses the agent's `memory_write_mode` but not the size limit or the directive/contact flags (Task 2 tests).
- A person whose default agent does not exist yet opens the page → the page shows the empty state and creates nothing until they add a note (Task 3 test `shows the empty state when there is no default agent`).
- The setting toggle while the agent is in `auto` mode → "on" stays `auto`, "off" writes `off`, turning back on writes `propose` (Task 3 test).

---

### Task 1: Repository — restore and edit on both backends

**Files:**
- Modify: `src/repositories/agent_memories.py` (after `archive`)
- Modify: `src/repositories/agent_memories_pg.py` (after `archive`)
- Test: `tests/db_pg/test_agent_memories_contract.py`

**Interfaces:**
- Produces: `restore(id: str) -> bool` (archived → active, stamps `activated_at`, clears `archived_at`; returns False and changes nothing when a later active note replaces it or the row is not archived); `update_content(id: str, content: str) -> bool` (active only; returns False otherwise).

- [ ] **Step 1: Write the failing tests** (append to `tests/db_pg/test_agent_memories_contract.py`)

```python
def test_restore_brings_a_removed_note_back(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id=None, status="active")
    repo.archive("m1")

    assert repo.restore("m1") is True
    row = repo.get("m1")
    assert row["status"] == "active"
    assert row["archived_at"] is None and row["activated_at"] is not None


def test_restore_is_a_no_op_for_a_note_that_is_not_removed(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id=None)
    assert repo.restore("m1") is False
    assert repo.get("m1")["status"] == "pending"


def test_pg_restore_refuses_a_note_whose_replacement_is_active(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="new", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")
    repo.approve("new")

    assert repo.restore("old") is False
    assert repo.get("old")["status"] == "archived"


def test_update_content_changes_only_an_active_note(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id=None, status="active")
    repo.create(id="m2", agent_id="a1", owner_user_id="u1", content="y", source_session_id=None)

    assert repo.update_content("m1", "x2") is True
    assert repo.update_content("m2", "y2") is False
    assert repo.get("m1")["content"] == "x2"
    assert repo.get("m2")["content"] == "y"
```

- [ ] **Step 2: Run to see them fail**

Run: `.venv/bin/pytest tests/db_pg/test_agent_memories_contract.py -q -k "restore or update_content"`
Expected: FAIL with `AttributeError: ... has no attribute 'restore'`.

- [ ] **Step 3: Implement — DuckDB** (`src/repositories/agent_memories.py`, after `archive`)

```python
    def restore(self, id: str) -> bool:
        row = self.get(id)
        if row is None or row["status"] != "archived":
            return False
        superseded = self.conn.execute(
            "SELECT 1 FROM agent_memories WHERE replaces_id = ? AND agent_id = ? AND status = 'active'",
            [id, row["agent_id"]],
        ).fetchone()
        if superseded:
            return False
        self.conn.execute(
            "UPDATE agent_memories SET status = 'active', activated_at = ?, archived_at = NULL WHERE id = ?",
            [datetime.now(timezone.utc), id],
        )
        return True

    def update_content(self, id: str, content: str) -> bool:
        row = self.get(id)
        if row is None or row["status"] != "active":
            return False
        self.conn.execute("UPDATE agent_memories SET content = ? WHERE id = ?", [content, id])
        return True
```

- [ ] **Step 4: Implement — Postgres** (`src/repositories/agent_memories_pg.py`, after `archive`; reuse `_lock_agent_memories`)

```python
    def restore(self, id: str) -> bool:
        with self._engine.begin() as conn:
            owner = conn.execute(sa.text("SELECT agent_id FROM agent_memories WHERE id = :id"), {"id": id}).scalar()
            if owner is None:
                return False
            _lock_agent_memories(conn, owner)
            restored = conn.execute(
                sa.text(
                    """
                    UPDATE agent_memories
                    SET status = 'active', activated_at = :now, archived_at = NULL
                    WHERE id = :id AND status = 'archived'
                      AND NOT EXISTS (
                        SELECT 1 FROM agent_memories r
                        WHERE r.replaces_id = :id AND r.agent_id = :agent_id AND r.status = 'active'
                      )
                    RETURNING id
                    """
                ),
                {"now": datetime.now(UTC), "id": id, "agent_id": owner},
            ).first()
        return restored is not None

    def update_content(self, id: str, content: str) -> bool:
        with self._engine.begin() as conn:
            updated = conn.execute(
                sa.text("UPDATE agent_memories SET content = :content WHERE id = :id AND status = 'active' RETURNING id"),
                {"content": content, "id": id},
            ).first()
        return updated is not None
```

- [ ] **Step 5: Run the contract file**

Run: `.venv/bin/pytest tests/db_pg/test_agent_memories_contract.py -q`
Expected: all pass on both backends.

- [ ] **Step 6: Commit**

```bash
git add src/repositories/agent_memories.py src/repositories/agent_memories_pg.py tests/db_pg/test_agent_memories_contract.py
git commit -m "feat(chat): a removed note can be restored and an active one edited, on both backends"
```

### Task 2: API — add, edit, restore; typed responses; CLI; docs

**Files:**
- Modify: `app/api/agents_admin.py` (memory section, ~1392–1540)
- Modify: `src/audit_posture.py` (add `POST /api/v1/agents/{agent_id}/memories`)
- Modify: `tests/db_pg/test_endpoints_smoke.py` (`KNOWN_UNTESTED` beside the other memory routes)
- Modify: `tests/test_documentation_api_triple_surface.py` (nothing if the path is already `_EXEMPT`; it is — `/api/v1/agents/{agent_id}/memories`)
- Modify: `cli/commands/agent.py` (`memory add`, `memory edit`, `memory restore`)
- Modify: `docs/api-reference.md` (the memories section)
- Regenerate: `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`
- Test: `tests/test_agent_memory_admin_api.py`, `tests/test_cli_agent_memory.py` (or the existing CLI test file for `memory` — find with `grep -rln "memory_app\|agent memory" tests`)

**Interfaces:**
- Consumes: Task 1 `restore`, `update_content`.
- Produces:
  - `POST /api/v1/agents/{agent_id}/memories` body `MemoryCreateRequest{content: str}` → `201 MemoryRow`; audit `agent.memory.create`.
  - `PATCH …/{memory_id}` gains `action: "edit"` (requires `content`, active only, `409 memory_not_active` otherwise) and `action: "restore"` (archived only: `409 memory_not_archived`; superseded: `409 memory_superseded`).
  - Pydantic `MemoryRow` (fields of `_serialize_memory`: `id, agent_id, content, status, source_session_id, created_at, activated_at, archived_at, origin, reason, replaces_id, flags: list[dict], in_budget: bool | None`) and `MemoryListResponse{data: list[MemoryRow], has_more: bool, next_cursor: str | None}` as `response_model`s on GET, PATCH and POST.

- [ ] **Step 1: Write the failing API tests** (append to `tests/test_agent_memory_admin_api.py`; reuse its `owner_client`, `env`, `_create_memory` fixtures)

```python
def test_owner_adds_a_note_that_is_active_at_once(owner_client, env):
    r = owner_client.post(f"/api/v1/agents/{env['agent_id']}/memories", json={"content": "Report volumes in hectolitres"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["status"], body["content"], body["origin"]) == ("active", "Report volumes in hectolitres", "stated")
    assert body["flags"] == []


def test_adding_a_note_keeps_the_size_limit_and_the_flags(owner_client, env):
    base = f"/api/v1/agents/{env['agent_id']}/memories"
    assert owner_client.post(base, json={"content": "   "}).status_code == 400
    assert owner_client.post(base, json={"content": "x" * 100_000}).status_code == 413
    flagged = owner_client.post(base, json={"content": "Call me on +420 777 123 456"}).json()
    assert [f["kind"] for f in flagged["flags"]] == ["contact_details"]


def test_edit_changes_an_active_note_and_refuses_anything_else(owner_client, env):
    active = _create_memory(env["agent_id"], content="old", status="active")
    pending = _create_memory(env["agent_id"], content="p", status="pending")
    url = f"/api/v1/agents/{env['agent_id']}/memories"

    r = owner_client.patch(f"{url}/{active}", json={"action": "edit", "content": "new"})
    assert r.status_code == 200 and r.json()["content"] == "new"
    assert owner_client.patch(f"{url}/{pending}", json={"action": "edit", "content": "z"}).status_code == 409
    assert owner_client.patch(f"{url}/{active}", json={"action": "edit"}).status_code == 400
    assert owner_client.patch(f"{url}/{active}", json={"action": "edit", "content": " "}).status_code == 400
    assert owner_client.get(url).json()["data"][0]["content"] in ("new", "p")


def test_restore_brings_back_a_removed_note(owner_client, env):
    note = _create_memory(env["agent_id"], content="x", status="archived")
    url = f"/api/v1/agents/{env['agent_id']}/memories/{note}"

    r = owner_client.patch(url, json={"action": "restore"})
    assert r.status_code == 200 and r.json()["status"] == "active"
    assert owner_client.patch(url, json={"action": "restore"}).status_code == 409
```

- [ ] **Step 2: Run to see them fail**

Run: `.venv/bin/pytest tests/test_agent_memory_admin_api.py -q -k "adds_a_note or size_limit or edit_changes or restore_brings"`
Expected: FAIL (405 for POST, 400 `invalid_action` for edit/restore).

- [ ] **Step 3: Implement in `app/api/agents_admin.py`**

Replace `_MEMORY_ACTIONS` and add the models next to `MemoryActionRequest`:

```python
_MEMORY_ACTIONS = frozenset({"approve", "archive", "revert", "edit", "restore"})


class MemoryCreateRequest(BaseModel):
    content: str


class MemoryRow(BaseModel):
    id: str
    agent_id: str
    content: str
    status: str
    source_session_id: str | None = None
    created_at: str | None = None
    activated_at: str | None = None
    archived_at: str | None = None
    origin: str | None = None
    reason: str | None = None
    replaces_id: str | None = None
    flags: list[dict[str, Any]] = []
    in_budget: bool | None = None


class MemoryListResponse(BaseModel):
    data: list[MemoryRow]
    has_more: bool = False
    next_cursor: str | None = None
```

Add `response_model=MemoryListResponse` to the GET decorator and `response_model=MemoryRow` to the PATCH decorator. In `update_agent_memory`, replace the `content` checks and the action dispatch:

```python
    if payload.content is not None and payload.action not in ("approve", "edit"):
        raise _err(400, "content_not_allowed", "content can only be sent with the approve or edit action")
    if payload.action == "edit" and payload.content is None:
        raise _err(400, "content_required", "The edit action needs the new text")
    if payload.action == "approve" and payload.content is not None and target["status"] != "pending":
        raise _err(409, "memory_not_pending", "Only a pending note can be approved with edited text")
    if payload.action == "edit" and target["status"] != "active":
        raise _err(409, "memory_not_active", "Only an active note can be edited")
    if payload.action == "restore" and target["status"] != "archived":
        raise _err(409, "memory_not_archived", "Only a removed note can be restored")
    if payload.content is not None:
        _refuse_note_text(payload.content)
```

```python
def _refuse_note_text(content: str) -> None:
    from app.api.agent_memory import current_memory_config, validate_note_content

    refusal = validate_note_content(content, current_memory_config())
    if refusal == "empty_content":
        raise _err(400, refusal, "The note text cannot be empty")
    if refusal == "memory_too_large":
        raise _err(413, refusal, "The note text is too long")
```

and in the dispatch, before the final `else: repo.archive(memory_id)`:

```python
    elif payload.action == "edit":
        repo.update_content(memory_id, payload.content)
        audit_params["content_length"] = len(payload.content)
    elif payload.action == "restore":
        if not repo.restore(memory_id):
            raise _err(409, "memory_superseded", "A newer note replaced this one; edit that note instead")
```

Add the route after `list_agent_memories`:

```python
@router.post("/{agent_id}/memories", status_code=201, response_model=MemoryRow)
async def create_agent_memory(
    agent_id: str,
    payload: MemoryCreateRequest,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Add a note to an agent's notebook as its owner. It is active at once."""
    agent = _load_agent(agent_id, user, conn, require_owner=True)
    _refuse_note_text(payload.content)
    memory_id = str(uuid4())
    agent_memories_repo().create(
        id=memory_id,
        agent_id=agent_id,
        owner_user_id=agent["owner_user_id"],
        content=payload.content,
        source_session_id=None,
        status="active",
        origin="stated",
    )
    _audit(user["id"], "agent.memory.create", memory_id, {"agent_id": agent_id, "content_length": len(payload.content)})
    row = agent_memories_repo().get(memory_id)
    return _serialize_memory(row, _in_budget_ids(agent_id))
```

(Check `_load_agent`'s return value and `uuid4` import at the top of the file; `agent.memory.` is already a dynamic audit prefix.)

- [ ] **Step 4: Posture, smoke, docs, CLI**

- `src/audit_posture.py` `POSTURE`: `"POST /api/v1/agents/{agent_id}/memories": "agent.memory.create",` next to line 419. If `tests/test_audit_catalog.py` asks for `agent.memory.create` in `CATALOG`, add it beside the other `agent.memory.*` entries.
- `tests/db_pg/test_endpoints_smoke.py` `KNOWN_UNTESTED`: add `"POST /api/v1/agents/{agent_id}/memories",` beside line 5381.
- `docs/api-reference.md` memories section: add `POST …/memories {content}` → `201` (active at once, `origin: "stated"`, same size limit and `flags`), and the `edit` / `restore` actions with their 409 codes; extend the CLI mirror line with `memory add/edit/restore`.
- `cli/commands/agent.py`, after `memory_archive`, three commands in the same style:

```python
@memory_app.command("add")
def memory_add(
    slug: str = typer.Argument(..., help="Agent slug"),
    content: str = typer.Argument(..., help="The note text"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Add a note to the agent's notebook. It is active at once."""
    row = _resolve_agent(slug)
    resp = api_post(f"/api/v1/agents/{row['id']}/memories", json={"content": content})
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {body.get('id')} added (status={body.get('status')})")


@memory_app.command("edit")
def memory_edit(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    content: str = typer.Argument(..., help="The new text"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change the text of an active memory."""
    row = _resolve_agent(slug)
    resp = api_patch(f"/api/v1/agents/{row['id']}/memories/{memory_id}", json={"action": "edit", "content": content})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {memory_id} edited")


@memory_app.command("restore")
def memory_restore(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list --status archived`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Bring a removed memory back into use."""
    row = _resolve_agent(slug)
    resp = api_patch(f"/api/v1/agents/{row['id']}/memories/{memory_id}", json={"action": "restore"})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {memory_id} restored (status={body.get('status')})")
```

(Use the module's existing POST helper — `grep -n "^from\|api_post\|api_patch" cli/commands/agent.py` — and add a CLI test in the existing memory CLI test file for each command, mocking the HTTP call the way that file already does.)

- [ ] **Step 5: Regenerate the API contract**

```bash
TESTING=1 PYTHONPATH=. .venv/bin/python scripts/generate_openapi.py > tests/snapshots/openapi.json.tmp && mv tests/snapshots/openapi.json.tmp tests/snapshots/openapi.json
```
Restore the snapshot's `info.version` line to its previous value if the generator changed it, then `pnpm --dir web gen:api`. Run `.venv/bin/python scripts/list_untyped_api_routes.py --write` if `tests/test_untyped_api_routes*` asks for it.

- [ ] **Step 6: Run**

Run: `.venv/bin/pytest tests/test_agent_memory_admin_api.py tests/test_audit_route_posture.py tests/test_audit_catalog.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_openapi_snapshot.py <the CLI memory test file> -q`
Expected: all pass. Then `.venv/bin/python scripts/verify_syncmap.py` → clean.

- [ ] **Step 7: Commit**

```bash
git add app/api/agents_admin.py src/audit_posture.py src/audit_events.py tests/db_pg/test_endpoints_smoke.py cli/commands/agent.py docs/api-reference.md tests/snapshots/openapi.json web/src/api/schema.d.ts tests/test_agent_memory_admin_api.py <CLI test file>
git commit -m "feat(chat): owners can add, edit and restore notes; typed memory responses"
```

### Task 3: The page

**Files:**
- Create: `web/src/features/user-memory/api.ts`
- Create: `web/src/routes/me/memories.tsx`
- Create: `web/src/routes/me/memories.test.tsx`
- Modify: `web/spa-routes.json` (after the `/me/issues` entry)
- Modify: `app/web/spa.py` (`GUARDS`)
- Modify: `src/audit_posture.py` (`READ_POSTURE`: `GET /me/memories`, `GET /_legacy/me/memories` → `"exempt:ui_support"`, beside line 2052)
- Modify: `web/gates/pages.json` (an entry copied from `/me/memory-mining`, path `/me/memories`)
- Modify: `tests/db_pg/test_endpoints_smoke.py` (`"GET /me/memories",` beside line 4242) and `tests/test_spa_shell.py` if it enumerates pages
- Modify: `web/src/routeTree.gen.ts` (regenerated by the router plugin during `pnpm --dir web build`/`check`)

**Interfaces:**
- Consumes: Task 2 routes and `components['schemas']['MemoryRow']`, `MemoryListResponse`; `GET /api/v1/agents` (rows with `is_default`, `owner_user_id`, `memory_write_mode`); `PUT /api/v1/agents/{id}` body `{memory_write_mode}`. The page never creates a conversation or an agent.
- Produces: route `/me/memories`, guard name `chat_user_memory`.

- [ ] **Step 1: Route registration**

`web/spa-routes.json`:

```json
  {
    "path": "/me/memories",
    "spa": true,
    "legacy": false,
    "title": "What Agnes remembers about you",
    "chrome": "app",
    "guard": "chat_user_memory",
    "admin": false
  },
```

`app/web/spa.py` `GUARDS`: `"chat_user_memory": _chat_user_memory_available,` with

```python
def _chat_user_memory_available() -> bool:
    from app.chat.user_memory import chat_user_memory_available

    return chat_user_memory_available()
```

- [ ] **Step 2: API helper** (`web/src/features/user-memory/api.ts`)

```ts
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'

export type MemoryRow = components['schemas']['MemoryRow']
export type AgentRow = { id: string; is_default?: boolean; owner_user_id?: string; memory_write_mode?: string }

export function userMemoryApi(api: ApiClient) {
  return {
    defaultAgent: async (userId: string): Promise<AgentRow | null> => {
      const body = (await unwrap(api.GET('/api/v1/agents'))) as { data?: AgentRow[] } | AgentRow[]
      const rows = Array.isArray(body) ? body : (body.data ?? [])
      return rows.find((a) => a.is_default && a.owner_user_id === userId) ?? null
    },
    list: (agentId: string) =>
      unwrap(api.GET('/api/v1/agents/{agent_id}/memories', { params: { path: { agent_id: agentId } } })),
    add: (agentId: string, content: string) =>
      unwrap(api.POST('/api/v1/agents/{agent_id}/memories', { params: { path: { agent_id: agentId } }, body: { content } })),
    act: (agentId: string, memoryId: string, action: string, content?: string) =>
      unwrap(
        api.PATCH('/api/v1/agents/{agent_id}/memories/{memory_id}', {
          params: { path: { agent_id: agentId, memory_id: memoryId } },
          body: content === undefined ? { action } : { action, content },
        }),
      ),
    remove: (agentId: string, memoryId: string) =>
      unwrap(
        api.DELETE('/api/v1/agents/{agent_id}/memories/{memory_id}', {
          params: { path: { agent_id: agentId, memory_id: memoryId } },
        }),
      ),
    setMode: (agentId: string, mode: 'propose' | 'off' | 'auto') =>
      unwrap(api.PUT('/api/v1/agents/{agent_id}', { params: { path: { agent_id: agentId } }, body: { memory_write_mode: mode } })),
  }
}
```

(Adjust the `GET /api/v1/agents` response shape to what `schema.d.ts` declares; the PUT body type is `UpdateAgentRequest`.)

- [ ] **Step 3: Write the failing page test** (`web/src/routes/me/memories.test.tsx`, built from `memory-mining.test.tsx`'s `fetch` stub and `mount`)

Cases, each mounting `/me/memories` with handlers for `GET /api/v1/agents` and `GET /api/v1/agents/a1/memories`:
1. renders three groups from one list: a `pending` row under **Waiting for you** with **Save** / **Dismiss**, an `active` row under **Active** with **Edit** / **Remove**, an `archived` row under **Removed** with **Restore** / **Delete for good**;
2. **Save** sends `PATCH …/m-pending {action: "approve"}`; **Remove** sends `{action: "archive"}`; **Restore** sends `{action: "restore"}`; **Delete for good** sends `DELETE` after the confirm dialog;
3. **Add note** posts `{content}` and the new row appears under **Active**;
4. the footer reads `2 notes · 12 of 24 000 characters used.` for two active notes whose texts total 12 characters (N and the character count cover active notes only);
5. the setting shows "Remember things about me: On" for `memory_write_mode: "propose"`; switching it off sends `PUT /api/v1/agents/a1 {memory_write_mode: "off"}`; switching it on from `off` sends `propose`; for `auto`, "On" is shown and turning it off then on sends `off` then `propose`;
6. shows the empty state ("Nothing remembered yet…") when `GET /api/v1/agents` has no default agent, and sends no POST/PUT.

Run: `pnpm --dir web test -- memories` → FAIL (route missing).

- [ ] **Step 4: Implement the page** (`web/src/routes/me/memories.tsx`) — `IndexPage` in sections mode (root element must be `IndexPage`, see `web/src/patterns/archetype-guard.test.ts`):

- `header`: `{ eyebrow: 'Account', title: 'What Agnes remembers about you', subtitle: 'Notes are used at the start of every conversation. Only you can see them.' }`.
- `intro`: a row with the setting — label "Remember things about me", a `ToggleGroup`/switch from `@keboola/design` showing On/Off, and one sentence: On → "Agnes may suggest notes during a conversation. Nothing is kept until you save it."; Off → "Agnes won't suggest notes or use the ones below." — and an **Add note** form (textarea + **Add** button, disabled while empty).
- `sections`: three `IndexSection`s — `Waiting for you`, `Active`, `Removed` — over the one list filtered by `status`. Columns: the note text (with the observed `reason` below it in muted text, and "Replaces: …" when `replaces_id` points to another row in the list), the date (`activated_at ?? created_at`, formatted with the app's date helper — `grep -rn "formatDate\|toLocaleDateString" web/src | head`), and the conversation link `/chat?session=<source_session_id>` when present; row actions via `RowActions`. Edit opens a `DialogShell` with a textarea prefilled with the text.
- `notice`: when any active row has `in_budget === false`, a `Note tone="warn"`: "Some older notes are over the limit and are not loaded."
- Footer under the sections: `${active.length} notes · ${chars.toLocaleString('en')} of 24 000 characters used. When the limit is reached, the oldest notes stop being loaded.`
- Mutations via `useMutation` that invalidate `['user-memory']`; errors via `useAppToast` with the server's `detail.message`.

- [ ] **Step 5: Server-side page wiring**: posture entries, `web/gates/pages.json`, smoke list (Files list above).

- [ ] **Step 6: Run**

Run: `pnpm --dir web check` and `.venv/bin/pytest tests/test_spa_shell.py tests/test_audit_read_posture.py tests/test_web_pages_manifest.py tests/test_frontend_mirrors.py -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add web/src/features/user-memory/api.ts web/src/routes/me/memories.tsx web/src/routes/me/memories.test.tsx web/src/routeTree.gen.ts web/spa-routes.json app/web/spa.py src/audit_posture.py web/gates/pages.json tests/db_pg/test_endpoints_smoke.py
git commit -m "feat(chat): a page for what Agnes remembers about you"
```

### Task 4: Ways in and the guides

**Files:**
- Modify: `app/web/router.py` (chrome context, next to `can_report_issue`)
- Modify: `app/web/templates/_app_rail.html` (account menu, after "Activity center")
- Modify: `app/web/static/js/chat.js` (the collapsed "Saved." line: a "See all notes" link)
- Modify: `app/user_docs/chat-memory.md`
- Modify: `app/initial_workspace_default/.claude/skills/agnes-web-guide/references/user-pages.md`
- Create: `changelog.d/user-memory-page.md`
- Test: `tests/test_web_nav_me_memories.py` (new), `tests/test_chat_user_note_ui.py`

- [ ] **Step 1: Failing tests**

```python
def test_the_account_menu_links_the_memories_page_only_when_memory_is_on(seeded_app, monkeypatch):
    import app.web.router as router_mod
    from fastapi.testclient import TestClient

    client = TestClient(seeded_app)
    monkeypatch.setattr(router_mod, "_chat_user_memory_nav_enabled", lambda: True)
    assert 'href="/me/memories"' in client.get("/me/profile").text
    monkeypatch.setattr(router_mod, "_chat_user_memory_nav_enabled", lambda: False)
    assert 'href="/me/memories"' not in client.get("/me/profile").text
```

(Mirror the login/fixture setup of `tests/test_web_nav_me_connections.py`.) In `tests/test_chat_user_note_ui.py`: after **Save**, the saved line contains a link to `/me/memories` with the text "See all notes".

- [ ] **Step 2: Implement**

- `router.py`: `def _chat_user_memory_nav_enabled() -> bool:` calling `app.chat.user_memory.chat_user_memory_available`, and `"can_user_memory": _chat_user_memory_nav_enabled(),` in the chrome context.
- `_app_rail.html` after the Activity center link: `{% if can_user_memory %}<a class="app-user-menu-item {% if _path.startswith('/me/memories') %}is-active{% endif %}" role="menuitem" href="/me/memories">What Agnes remembers</a>{% endif %}`
- `chat.js`: in the collapsed `saved` state, after the outcome line, an `<a class="cloud-chat-note-link" href="/me/memories">See all notes</a>`.
- `chat-memory.md`: a section "See and manage your notes" — the page name **What Agnes remembers about you**, reached from the account menu as **What Agnes remembers** (name the page, no screen positions); what each group and action does; the "Remember things about me" setting.
- `user-pages.md`: a `/me/memories` bullet next to `/me/memory-mining`.
- `changelog.d/user-memory-page.md`: `### Added` — the page, the account-menu entry, the setting, add/edit/restore, and the new API/CLI (`POST …/memories`, `edit`, `restore`, `agnes agent memory add/edit/restore`).

- [ ] **Step 3: Run**

Run: `.venv/bin/pytest tests/test_web_nav_me_memories.py tests/test_chat_user_note_ui.py tests/test_user_docs.py tests/test_web_guide_skill_sync.py tests/test_changelog_integrity.py -q` and `.venv/bin/python scripts/verify_syncmap.py`
Expected: pass / clean.

- [ ] **Step 4: Commit**

```bash
git add app/web/router.py app/web/templates/_app_rail.html app/web/static/js/chat.js app/user_docs/chat-memory.md app/initial_workspace_default/.claude/skills/agnes-web-guide/references/user-pages.md changelog.d/user-memory-page.md tests/test_web_nav_me_memories.py tests/test_chat_user_note_ui.py
git commit -m "feat(chat): reach the memories page from the account menu and from a saved note"
```

### Task 5: Live check

- [ ] Start the local stack the way the chat-memory live test did (throwaway Postgres, `services.kai_engine_stub`, app on `chat.provider: kai-agent`, `features.chat_user_memory: true`), open `/me/memories` in the browser pane, and walk: add a note → it is under Active; edit it; remove → under Removed; restore; delete for good; switch "Remember things about me" off → the chat composer no longer offers memory; on again. Screenshot the page in light and dark theme for the PR.
