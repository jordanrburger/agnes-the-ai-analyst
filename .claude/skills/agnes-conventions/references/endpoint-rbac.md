# Playbook: new REST endpoint + RBAC gate

## Files

1. `app/api/<feature>.py` — define `router = APIRouter(prefix="/api/<feature>", tags=["<feature>"])`.
2. `app/main.py` — import + `app.include_router(<feature>_router)` (the router imports block
   and the `include_router` block in `app/main.py`).

## Choose the gate (both in `app/auth/access.py`)

Every route carries an explicit authorization policy: one of the two gates
below, a plain authenticated dependency (e.g. `get_current_user`) only for
genuinely self-service routes, or a documented `_EXEMPT` entry in
`tests/test_route_auth_guard.py` for routes that authenticate otherwise.

- **`require_admin`** (`app/auth/access.py::require_admin`) — app-level mutations only admins
  may do (create/delete, run sync, configure). Denies session-principal tokens.
  Use: `_user: dict = Depends(require_admin)`. Example: `app/api/admin_bigquery_test.py::test_connection`.
- **`require_resource_access(ResourceType.X, "{path_param}")`**
  (`app/auth/access.py::require_resource_access`) — entity-scoped access. It's a FACTORY returning a
  dependency; the 2nd arg is a format string resolved against the route's
  path params at request time. Its admin short-circuit (`can_access`) is decided
  on the user id: an elevated admin passes, a paused admin does not, and the
  credential's surface is not looked at. Where a narrowed credential
  (`surface='stack'`) or a view-as must not reach other people's data, the handler
  adds the check through `is_unrestricted_admin` (`app/auth/access.py`, which asks
  `app/auth/elevation.py::admin_reach` with the user dict: elevation and credential
  surface), and for another person's private item through the resource's
  owner-aware helper (`unrestricted_admin_reaches`), never `is_user_admin`
  ([RBAC → Admin elevation consent gate](../../../../docs/RBAC.md#admin-elevation-consent-gate)).
  When you change such a read, a listing or a derived-access path, run it with a
  narrowed admin token: its own resource is served, a foreign private one is refused.
  A read of one chat session by id (a GET or WebSocket route with `{chat_id}` or
  `{session_id}`) also answers 404 when `session_audience.hidden_under_view_as` is
  true, as `list_messages` does; a listing drops `hidden_ids_under_view_as`.
  `tests/test_chat_session_visibility_guard.py` fails on a route that does not reach it.
  Examples: `app/api/marketplace.py::curated_detail` (interpolated), `app/api/chat.py::require_chat_access` (fixed id).

```python
from app.auth.access import require_resource_access
from app.resource_types import ResourceType

@router.get("/{plugin_id}")
def detail(plugin_id: str,
    _u: dict = Depends(require_resource_access(ResourceType.MARKETPLACE_PLUGIN, "{plugin_id}"))):
    ...
```

## Request and response models

Defaults for new routes; an existing documented contract that differs stays,
and a PR that adds a new exception names it.

- A closed application-owned JSON request body is a pydantic model with
  `extra='forbid'` (a model that keeps unknown keys so its handler can answer
  with a domain-specific refusal, such as `ShareStopRequest`, stays
  `extra='allow'`); every
  free-text field has `max_length` and refuses the control and bidi characters
  its content does not need (multiline text and SQL keep line breaks and tabs);
  a shared password has a minimum length; an admin-writable config value has a
  format validator. A provider's protocol envelope (a webhook delivery) keeps
  its documented shape and its bounded parsing. An upload keeps its declared
  wire format (multipart or a raw body) and is streamed with a size bound.
  Its type is checked against its bytes (and its extension where it has one);
  a declared type that passes the check may choose between overlapping text
  formats.
- A field is validated once, server-side, at its domain boundary: the single,
  bulk, import and every other transport path that writes it call the same
  validator with the same limits. A declared upload type is never trusted
  without that check.
- After the route-wide gates (authorization, feature switch, backend), an
  operation that needs a live reference resolves it (404) before any state
  check on it (409); a documented idempotent outcome (a replayed receipt, a delete of
  an already-absent row) stays a success. A write and its preview share one
  version check.
- A write that returns the resource's ordinary representation uses the response
  model and mapper of its read route; an operation-specific envelope (a one-time
  secret on create or rotate) stays its own model.

## `def` or `async def`

An HTTP handler that does blocking work (reads app-state, touches files, or
CPU work that can exceed 10 ms on production-size input) and needs nothing
from the running loop is a plain `def`, which FastAPI runs in the
threadpool; a step that holds the GIL past 10 ms in one native call (a long
`re` match) goes to a subprocess instead. FastAPI still serializes an ordinary
materialized return value on the loop, so a large one is encoded to its final bytes off the loop (a
subprocess when one encoder call would hold the GIL past 10 ms) and returned
as a `Response` of those bytes; measure it with gzip negotiated too, since the
gzip middleware compresses an eligible body on the loop.
Before converting an `async def` handler, check that no code awaits it
directly. A cheap handler, one that awaits
something, needs the running loop (`asyncio.create_task`), sets a `ContextVar`
later code reads, or is a WebSocket endpoint stays `async def` and offloads
every blocking or CPU-heavy step. Replacing a body parameter with a raw
`Request` or a model return with a returned `Response` is an API contract
change. `tests/test_event_loop_offload_guard.py` pins the auth dependencies
and listed routes as `def`
([`CONTRIBUTING.md` → "Keep the event loop free"](../../../../CONTRIBUTING.md#keep-the-event-loop-free), [`docs/event-loop.md`](../../../../docs/event-loop.md)).

## New resource type? (one file: `app/resource_types.py`)

1. Add a `ResourceType` StrEnum member (`app/resource_types.py::ResourceType`) — value is
   persisted in `resource_grants.resource_type`; never rename an existing member.
2. Write a `list_blocks` delegate `(conn) -> list[Block]` returning
   `[{id, name, items:[{resource_id, name, ...}]}]` where `resource_id` matches
   what's stored in grants.
3. Register a `ResourceTypeSpec` in `RESOURCE_TYPES` (`app/resource_types.py::RESOURCE_TYPES`)
   with `key`, `display_name`, `description`, `id_format`, `list_blocks`.
   No DB migration — the admin `/access` page picks it up automatically.

## Coverage — CLI + MCP (required)

A new `/api/*` endpoint is not done when it returns 200. It must also be:

- **CLI:** add a subcommand under `cli/commands/` calling it via
  `api_get/post/put/delete` from `cli/client.py` (1:1 mapping, see
  `cli/commands/admin_data_package.py:1`).
- **MCP:** a foundation tool in `app/api/mcp/foundation_tools.py`
  (`register_foundation_tools` + `FOUNDATION_TOOL_NAMES`), or a `tool_registry`
  passthrough row (`app/api/mcp/tools_generator.py::passthrough_catalog`). The stdio
  `cli/mcp/server.py` is a closed set pinned by `tests/test_mcp_tool_parity.py`.
- Refresh `tests/snapshots/openapi.json`: `make update-openapi-snapshot`.

Exempt: health checks, webhooks, OAuth callbacks, internal/SSE. Two structural
gates enforce this: `tests/test_documentation_api_triple_surface.py` (new endpoints
must be classified triple-surface or exempt) and `tests/test_api_docs_coverage.py`
(docs). See CONTRIBUTING.md → API coverage.

## Steps

1. Create the router, register it in `app/main.py`, add the gate, (new resource
   type if needed).
2. Run it: call the route with and without access (403 / 200) on a local app.
   A new test only if the gate is new logic, not a standard dependency
   (`CONTRIBUTING.md` → *Tests are the exception, not the default*, exception 2).

## Anchors

- gates: `app/auth/access.py::require_admin`, `app/auth/access.py::require_resource_access`
- gated examples: `app/api/admin_bigquery_test.py::test_connection`, `app/api/marketplace.py::curated_detail`, `app/api/chat.py::require_chat_access`
- resource types: `app/resource_types.py::ResourceType`, `app/resource_types.py::RESOURCE_TYPES`
- router registration: `app/main.py` router imports block and `include_router` block
