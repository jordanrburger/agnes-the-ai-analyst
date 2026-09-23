# Desktop/Web IA Parity — Step 1 (Server + CLI) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend the Agnes server and CLI so every web surface the macOS desktop must mirror (Library, conversations, suggestions, account, agents, search, upload) is reachable through one authorization-aware server function and a `--json` CLI command, with no desktop-side derivation.

**Architecture:** Three derived page models the web renders today — Library rows, chat suggestions, agent cards — move into importable server modules (`app/library_model.py`, `app/chat/suggestions.py`, `app/agents_model.py`) that take an explicit `AuthContext` (credential kind, principal, feature flags) as input. The web page route and a new REST endpoint both call the same function; a per-endpoint serializer is the only place that decides what leaves the server. Each endpoint gets a `agnes …` CLI façade with `--json`, typed errors and hints. Nothing is reimplemented client-side.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, Typer (CLI), Jinja2 templates, pytest (`shared_app` / `seeded_app` fixtures), Postgres-only app state (A3 ratchet), `httpx` for CLI and MCP tools.

**Spec:** `docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md` (step 1 = §5.1–§5.10, plus the server half of §3.7, §4, §7, §8). Executors read the spec and this plan together.

## Global Constraints

Copied verbatim from the spec; every task's requirements implicitly include this section.

- §2.2: "The CLI stays the only boundary. The desktop never calls REST and never reads the token (unchanged from #2488). When a web surface has no CLI equivalent, this design extends the CLI, and the server where the web computes something client-side; it does not let the desktop diverge."
- §2.3: "Parity by construction, with authorization as an explicit input. Every derived model the web renders (Library rows, suggested actions, agent cards, rail visibility) is produced by one server function whose inputs are the effective authorization context (credential kind: interactive session, full-surface PAT, stack PAT; group membership; admin elevation state), the instance feature flags (`can_chat`, `can_agent_profiles`, data apps, news) and the query. The web page and the CLI `--json` command call the same function with their own context. Equal contexts give equal output; a weaker credential gives a documented, tested subset, never a guess. Extracting a template model must not expose session-only fields to a PAT caller: the function's output is typed and the API serializer is the one place that decides what leaves the server."
- §2.6: "Agent management needs an interactive session token that a PAT-backed CLI does not hold (the server answers 403 to any PAT)."
- §5 preamble: "Every new command follows the command-UX standard (`--json`, `--limit`, positional search term, "not found" hints via `cli/query_hints.py`), the triple-surface rules, audit posture, OpenAPI snapshot, `changelog.d` fragment and tests. Shapes are normative; unknown fields must be ignored by clients and unknown enum values rendered as their `label`, so a newer server never breaks an older desktop."
- §5.1: "`agnes library` is a **façade**: it presents the unified Library view and wraps the same server services the specialist commands use. `agnes stack`, `agnes marketplace`, `agnes my-stack` and `agnes catalog` stay as they are; their help text cross-links `agnes library` and the reverse. The façade never shells out to other CLI commands."
- §5.1: "`access.requirement`: `required`, `available`, `none`; `member` is membership in the default agent's stack; `actions.*.reason` is a closed vocabulary (`already_member`, `not_member`, `required_by_admin`, `admin_only`, `unsupported_kind`, `interactive_session_required`)."
- §5.1: "`total` per section counts all authorized matches for the current query, not the returned page; `counts.in_stack` is the "Agents use it" number."
- §5.4: "Filtering to the caller's stack happens inside the function, before any caching; the response is never cached across users." and "A failed fetch is distinguishable from an empty result (typed error vs `items: []`)."
- §5.5: "The `web_url` is the canonical externally reachable base URL configured on the server (`instance.yaml`), not the CLI's API URL."
- §5.6: "Every "Opens in your browser" link is `instance.web_url` plus a web path from the data (`detail_path`, `browse_path`, agent builder paths). The desktop never hardcodes a host and never appends credentials."
- §5.7: "Existing fields stay; the snapshot change is additive."
- §5.8: "Typed errors `not_signed_in` and `credential_expired` are shared by every command so the desktop can map them to one state (3.8)."
- §5.10: "The two uploads keep their distinct labels: "Attach a file" in the composer (web wording) and "Upload a file" in Library."
- §4: "Server-provided labels (Library access pills and reasons, sharing and owner labels, suggestion labels) are not in the catalog; they arrive with the data and take precedence over any local text."
- §4: "a test renders each covered page for a seeded user and asserts the catalog text for each key appears in the rendered HTML at the recorded location (selector), with interpolation variables substituted. This is a rendered check, not a substring grep over sources."
- §8: "Server and CLI stay backward compatible across one minor version."

Repo constraints (`CLAUDE.md`, binding):

- **PG-first (A3):** no new `src/repositories/<name>.py` DuckDB repo module, no new `_REGISTRY` DuckDB backend entry, no new `src/db.py` `_vN_to_v(N+1)` step. This plan adds **no repository and no migration at all** — every task reads through existing repos and services.
- **Audit:** every new mutating, `GET` and WebSocket route declares its posture in `src/audit_posture.py` (`POSTURE` / `READ_POSTURE`), using a cataloged action from `src/audit_events.py::CATALOG` or `exempt:<reason>` from the closed `EXEMPT_REASONS` vocabulary (`health`, `self`, `ui_support`, `static`, `noise`).
- **Triple surface:** every new `/api/*` path must appear in `tests/test_documentation_api_triple_surface.py` — either in `_COHORT` (with a CLI command *and* an MCP tool) or in `_EXEMPT` with a written reason.
- **Vendor-agnostic:** no customer names, hostnames, project ids or internal URLs in code, tests, docs, commit messages.
- **No hardcoded values:** page sizes, caps and timeouts are named module constants; no invented defaults for required configuration.
- **`--json` on every read**, `--limit` where a list can grow, positional search term, "not found" hints via `cli/query_hints.py`.
- **Commits:** clean, concise, no AI attribution trailer (no `Co-Authored-By`), no PR-body footer added by the plan.
- **CHANGELOG:** one fragment, `changelog.d/desktop-web-ia-parity-server-cli.md`, added in Task 13 (never edit `CHANGELOG.md`).
- **Tests:** never call `create_app()` in a function-scoped fixture — request `shared_app` or `seeded_app`.

## Test Lanes

Per task, run the named test file(s) directly. Before the final push (after Task 13):

```bash
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q
```

## File Structure

New files:

| File | Responsibility |
|---|---|
| `app/auth_context.py` | `AuthContext` dataclass + `build_auth_context()`; the one classifier of credential kind, admin elevation and feature flags. |
| `app/cursor.py` | Opaque offset cursor encode/decode shared by Library and conversation paging. |
| `app/library_model.py` | `build_library_model(auth, query, conn)` — the Library rows/sections/tabs/counts/definitions the web page renders, with structured `owner`/`sharing`/`access`; plus `LIBRARY_DISPATCH`. |
| `app/api/library.py` | `GET /api/library`, `GET /api/library/{kind}/{item_id}`, membership POST/DELETE; the serializer that strips session-only fields. |
| `app/chat/suggestions.py` | `build_suggestions(auth, snapshot)` — the Python port of `chat_dashboard.js`'s task selection. |
| `app/agents_model.py` | `build_agent_card(row, auth)` — status, role, counts, ownership, management block. |
| `cli/commands/library.py` | `agnes library list|show|add|remove|upload`. |
| `clients/shared/vocabulary.json` | Shared chrome-string catalog with web locations + `desktop_only` exception registry. |
| `docs/cli-library.md` | User reference for the new CLI surface. |

Modified files: `app/web/router.py` (library page route, agents page context), `app/api/chat.py` (sessions listing, suggestions route), `app/api/me.py` (`GET /api/me`), `app/api/agents_admin.py` (`card` block), `app/api/mcp/foundation_tools.py` (new tools), `cli/commands/{chat,auth,status,search,stack,marketplace,my_stack}.py`, `cli/main.py`, `src/audit_events.py`, `src/audit_posture.py`, `tests/test_documentation_api_triple_surface.py`, `tests/snapshots/openapi.json`, `docs/api-reference.md`.

---

### Task 1: `AuthContext` and the extracted Library model

**Files:**
- Create: `app/auth_context.py`
- Create: `app/library_model.py`
- Modify: `app/web/router.py` (`library_page`, around `app/web/router.py:2707-4530`)
- Test: `tests/test_auth_context.py`, `tests/test_library_model.py`, `tests/test_library_page_api_parity.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces:
  - `app.auth_context.AuthContext` — frozen dataclass with fields `user: dict`, `account_id: str`, `email: str`, `credential: str`, `is_admin: bool`, `admin_elevated: bool`, `features: dict[str, bool]`.
  - `app.auth_context.build_auth_context(user: dict, *, request=None, conn=None) -> AuthContext`.
  - Credential constants `CREDENTIAL_SESSION = "session"`, `CREDENTIAL_USER_PAT = "user_pat"`, `CREDENTIAL_STACK_PAT = "stack_pat"`, `CREDENTIAL_AGENT_PAT = "agent_pat"`.
  - `app.library_model.LibraryQuery` — frozen dataclass `tab: str | None`, `section: str | None`, `query: str`, `filters: tuple[str, ...]`, `sort: str | None`, `in_stack: bool`, `limit: int`, `cursor: str | None`.
  - `app.library_model.build_library_model(auth: AuthContext, query: LibraryQuery, conn) -> dict` returning `{"definitions": {...}, "counts": {...}, "tabs": [...], "rows": [...], "load_errors": [...], "next_cursor": str | None}`; every row carries both the existing template keys (`title`, `stack_pill`, `type_key`, …) and the structured blocks `owner`, `sharing`, `access`, `backing`, `detail_path`, `key`, `kind`.
  - Reason constants `REASON_ALREADY_MEMBER`, `REASON_NOT_MEMBER`, `REASON_REQUIRED_BY_ADMIN`, `REASON_ADMIN_ONLY`, `REASON_UNSUPPORTED_KIND`, `REASON_INTERACTIVE_SESSION_REQUIRED` (values are the spec's closed vocabulary strings).

- [ ] **Step 1: Write the failing `AuthContext` test**

```python
# tests/test_auth_context.py
"""AuthContext — the one classifier of credential kind + feature flags."""

from app.auth_context import (
    CREDENTIAL_SESSION,
    CREDENTIAL_STACK_PAT,
    CREDENTIAL_USER_PAT,
    build_auth_context,
)


def test_session_cookie_user_is_classified_as_session():
    ctx = build_auth_context({"id": "u1", "email": "a@example.com"})
    assert ctx.credential == CREDENTIAL_SESSION
    assert ctx.account_id == "u1"


def test_stack_surface_pat_is_classified_as_stack_pat():
    user = {"id": "u1", "email": "a@example.com", "token_type": "pat", "credential_surface": "stack"}
    assert build_auth_context(user).credential == CREDENTIAL_STACK_PAT


def test_full_surface_pat_is_classified_as_user_pat():
    user = {"id": "u1", "email": "a@example.com", "token_type": "pat", "credential_surface": "all"}
    assert build_auth_context(user).credential == CREDENTIAL_USER_PAT


def test_features_carry_the_rail_gates():
    ctx = build_auth_context({"id": "u1", "email": "a@example.com"})
    assert set(ctx.features) == {"can_chat", "can_agent_profiles", "can_news", "password_auth", "data_apps"}
```

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_auth_context.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.auth_context'`

- [ ] **Step 3: Implement `app/auth_context.py`**

```python
"""The effective authorization context every derived page model takes as input.

Spec: docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md §2.3.
One classifier, so the web page, the REST endpoint and the CLI all describe the
same caller the same way — and so a weaker credential produces a documented
subset rather than a guess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Credential kinds, spelled exactly as they appear on the wire
#: (`generated_for.credential` in GET /api/library, `credential` in GET /api/me).
CREDENTIAL_SESSION = "session"
CREDENTIAL_USER_PAT = "user_pat"
CREDENTIAL_STACK_PAT = "stack_pat"
CREDENTIAL_AGENT_PAT = "agent_pat"

#: The rail's own feature gates (app/web/router.py's chrome context), named once
#: so `/api/me` and the desktop read the same keys the templates branch on.
FEATURE_KEYS = ("can_chat", "can_agent_profiles", "can_news", "password_auth", "data_apps")


@dataclass(frozen=True)
class AuthContext:
    user: dict[str, Any]
    account_id: str
    email: str
    credential: str
    is_admin: bool = False
    admin_elevated: bool = False
    features: dict[str, bool] = field(default_factory=dict)


def classify_credential(user: dict[str, Any]) -> str:
    """Credential kind from the resolved user dict.

    `token_type` is stamped by `app.auth.pat_resolver.resolve_token_to_user`;
    `credential_surface` by the same resolver from the PAT row's `surface`
    column (see `src/rbac.py::_credential_surface`). Anything without those
    keys is an interactive session — the same fail-open-to-session reading
    `_credential_surface` uses, and the widest authority any of them holds.
    """
    token_type = (user.get("token_type") or "").strip()
    if token_type == "agent_pat":
        return CREDENTIAL_AGENT_PAT
    if token_type == "pat":
        surface = (user.get("credential_surface") or "all").strip()
        return CREDENTIAL_USER_PAT if surface == "all" else CREDENTIAL_STACK_PAT
    return CREDENTIAL_SESSION


def _features(conn: Any) -> dict[str, bool]:
    from app.instance_config import (
        get_agent_profiles_enabled,
        get_news_enabled,
        get_password_auth_enabled,
    )

    from app.web.router import _data_apps_nav_enabled

    return {
        "can_chat": True,
        "can_agent_profiles": bool(get_agent_profiles_enabled()),
        "can_news": bool(get_news_enabled()),
        "password_auth": bool(get_password_auth_enabled()),
        "data_apps": bool(_data_apps_nav_enabled()),
    }


def build_auth_context(user: dict[str, Any], *, request: Any = None, conn: Any = None) -> AuthContext:
    """Classify one caller. Never raises: a feature-flag read that fails
    degrades that flag to False rather than taking a page down."""
    from app.auth.access import is_user_admin

    uid = str(user.get("id") or "")
    try:
        is_admin = bool(is_user_admin(uid, conn)) if uid else False
    except Exception:  # noqa: BLE001 - a flag must never 500 the caller's page
        is_admin = False
    try:
        from app.auth.elevation import elevation_paused

        admin_elevated = is_admin and not elevation_paused(uid)
    except Exception:  # noqa: BLE001
        admin_elevated = False
    try:
        features = _features(conn)
    except Exception:  # noqa: BLE001
        features = dict.fromkeys(FEATURE_KEYS, False)
    return AuthContext(
        user=user,
        account_id=uid,
        email=str(user.get("email") or ""),
        credential=classify_credential(user),
        is_admin=is_admin,
        admin_elevated=admin_elevated,
        features=features,
    )
```

Note for the implementer: `get_password_auth_enabled` may not exist under that exact name — resolve the real accessor from `app/instance_config.py` (`grep -n "password" app/instance_config.py`) and use it; the key on the wire stays `password_auth`. `_features` must not invent a default for a flag whose accessor is missing — add the accessor or raise.

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/test_auth_context.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Write the failing Library-model test**

```python
# tests/test_library_model.py
"""build_library_model — the rows the Library page and GET /api/library share."""

import pytest
from fastapi.testclient import TestClient

from app.auth_context import build_auth_context
from app.library_model import LibraryQuery, build_library_model


@pytest.fixture
def ctx(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return seeded_app


def test_model_has_both_tabs_in_web_order(ctx, seeded_users):
    auth = build_auth_context(seeded_users["member"])
    model = build_library_model(auth, LibraryQuery(), conn=None)
    assert [t["key"] for t in model["tabs"]] == ["knowledge", "capabilities"]
    assert [t["label"] for t in model["tabs"]] == ["Knowledge", "Capabilities"]


def test_every_row_carries_the_structured_access_block(ctx, seeded_users):
    auth = build_auth_context(seeded_users["member"])
    model = build_library_model(auth, LibraryQuery(), conn=None)
    for row in model["rows"]:
        assert set(row["access"]) == {"member", "requirement", "label", "actions"}
        assert set(row["access"]["actions"]) == {"add", "remove"}
        assert row["access"]["requirement"] in {"required", "available", "none"}
        assert row["owner"]["kind"] in {"me", "user", "workspace", "organization"}
        assert row["sharing"]["kind"] in {"private", "everyone", "shared_with_me", "group"}


def test_section_total_counts_all_matches_not_the_page(ctx, seeded_users):
    auth = build_auth_context(seeded_users["member"])
    full = build_library_model(auth, LibraryQuery(), conn=None)
    paged = build_library_model(auth, LibraryQuery(limit=1), conn=None)
    assert len(paged["rows"]) <= 1
    totals_full = {s["key"]: s["total"] for t in full["tabs"] for s in t["sections"]}
    totals_paged = {s["key"]: s["total"] for t in paged["tabs"] for s in t["sections"]}
    assert totals_paged == totals_full
```

The fixture names `seeded_app` / `seeded_users` come from `tests/conftest.py`; run `grep -n "def seeded_users\|def seeded_app" tests/conftest.py` and adapt the accessor for the four seeded role users if the name differs (do not build a new app fixture).

- [ ] **Step 6: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_library_model.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.library_model'`

- [ ] **Step 7: Create `app/library_model.py` by moving the row-building body out of `library_page`**

Mechanical extraction, in this order — do not rewrite logic:

1. Move `_library_row_base`, `_library_child_row`, `_library_type_map`, `_SKILL_VISIBILITY`, `_LOCKED_STACK_TOOLTIP`, `_GRANTED_STACK_TOOLTIP`, the `_AGENT_*` label constants, `_SECTION_ORDER`, `_SECTION_TAB`, `_SECTION_LABELS`, `_SECTION_HINTS`, `_SECTION_KINDS`, `_TAB_KNOWLEDGE`, `_TAB_CAPABILITIES`, `_TAB_LABELS` and `_section_rows` from `app/web/router.py` into `app/library_model.py` verbatim, keeping their comments.
2. Move the row-gathering body of `library_page` (everything from `uid = user.get("id")` down to and including the `library_sections` / `library_tabs` assembly) into `build_library_model`, replacing `user` reads with `auth.user` and `caller_is_admin` with `auth.is_admin`.
3. `app/web/router.py` re-imports the moved names (`from app.library_model import _library_child_row, _library_type_map, ...`) so the sibling routes at `router.py:5883`, `:6042`, `:6147`, `:6196`, `:6244` keep working unchanged.
4. `library_page` becomes: build the context, call `build_library_model`, then compute page-only chrome (facets, age buckets, ownership tallies, `library_grantable_exists`, query-param presets) from `model["rows"]` exactly as today.

Then add the structured blocks (new code, additive — the template keeps reading the old keys):

```python
#: The closed `actions.*.reason` vocabulary (spec §5.1). Constants, because
#: the CLI renders a hint per reason and the desktop switches on them: a
#: fifth spelling of "already in" is how a client silently stops matching.
REASON_ALREADY_MEMBER = "already_member"
REASON_NOT_MEMBER = "not_member"
REASON_REQUIRED_BY_ADMIN = "required_by_admin"
REASON_ADMIN_ONLY = "admin_only"
REASON_UNSUPPORTED_KIND = "unsupported_kind"
REASON_INTERACTIVE_SESSION_REQUIRED = "interactive_session_required"

#: Backing service per kind — normative for `library add|remove` (spec §5.1).
#: `add`/`remove` are (method, path-template) or None when the kind has no
#: membership action at all.
LIBRARY_DISPATCH: dict[str, dict] = {
    "data_package": {
        "service": "stack",
        "add": ("POST", "/api/stack/subscribe"),
        "remove": ("DELETE", "/api/stack/subscription/{type}/{id}"),
    },
    "memory_domain": {
        "service": "stack",
        "add": ("POST", "/api/stack/subscribe"),
        "remove": ("DELETE", "/api/stack/subscription/{type}/{id}"),
    },
    "files": {
        "service": "stack_artefacts",
        "add": ("POST", "/api/stack/artefacts/{id}"),
        "remove": ("DELETE", "/api/stack/artefacts/{id}"),
    },
    "data_app": {"service": "data_apps", "add": None, "remove": None},
    "recipe": {"service": "recipes", "add": ("POST", "/api/stack/subscribe"),
               "remove": ("DELETE", "/api/stack/subscription/{type}/{id}")},
    "skill": {"service": "marketplace", "add": ("POST", "/api/store/entities/{id}/install"),
              "remove": ("DELETE", "/api/store/entities/{id}/install")},
    "plugin": {"service": "marketplace",
               "add": ("POST", "/api/marketplace/curated/{marketplace_id}/{plugin_name}/install"),
               "remove": ("DELETE", "/api/marketplace/curated/{marketplace_id}/{plugin_name}/install")},
    "agent": {"service": "marketplace", "add": ("POST", "/api/store/entities/{id}/install"),
              "remove": ("DELETE", "/api/store/entities/{id}/install")},
}


def _access_block(row: dict, auth) -> dict:
    """The Access cell as structured data (spec §5.1, decision 4).

    Derived from the SAME `stack_*` fields the template renders, so the pill a
    reader sees and the `actions` a client acts on cannot disagree.
    """
    member = bool(row.get("stack_state") == "in_stack")
    requirement = "required" if row.get("requirement") == "required" else ("available" if not member else "required")
    if row.get("kind") not in LIBRARY_DISPATCH or LIBRARY_DISPATCH[row["kind"]]["add"] is None:
        add = {"available": False, "reason": REASON_UNSUPPORTED_KIND, "label": None}
        remove = {"available": False, "reason": REASON_UNSUPPORTED_KIND, "label": None}
    else:
        add = (
            {"available": False, "reason": REASON_ALREADY_MEMBER, "label": None}
            if member
            else {"available": bool(row.get("stack_addable")),
                  "reason": None if row.get("stack_addable") else REASON_ADMIN_ONLY,
                  "label": row.get("stack_action") or None}
        )
        remove = (
            {"available": bool(row.get("stack_removable")),
             "reason": None if row.get("stack_removable") else REASON_REQUIRED_BY_ADMIN,
             "label": row.get("stack_undo") or (LOCKED_LABEL if row.get("stack_locked") else None)}
            if member
            else {"available": False, "reason": REASON_NOT_MEMBER, "label": None}
        )
    return {
        "member": member,
        "requirement": requirement if member or row.get("requirement") else "none",
        "label": row.get("stack_pill") or None,
        "actions": {"add": add, "remove": remove},
    }
```

`LOCKED_LABEL = "Required by your admin"` is a module constant beside the tooltips. Add `_owner_block(row)` and `_sharing_block(row)` in the same shape, mapping the existing `ownership` / `owner_label` / `visibility` / `visibility_label` fields onto the spec's `kind`/`label`/`name`/`is_me` and `kind`/`label` enums. Attach all three plus `key = f"{kind}:{id}"`, `backing`, and `detail_path = row["href"]` to every row inside the existing assembly loop.

Paging: slice rows at the end of `build_library_model` using `app.cursor` (Task 2 creates it — for this task define `LIBRARY_DEFAULT_PAGE_SIZE = 50` and `LIBRARY_MAX_PAGE_SIZE = 200` and return `next_cursor=None` with a `# Task 2 wires the cursor` note only if Task 2 has not landed; if it has, use it).

- [ ] **Step 8: Run the model test**

Run: `.venv/bin/pytest tests/test_library_model.py -v`
Expected: PASS (3 passed)

- [ ] **Step 9: Write the page-vs-model parity fixture and test**

```python
# tests/test_library_page_api_parity.py
"""The /library page and build_library_model must show the same rows.

The parity fixture is the seam this whole design rests on (spec §2.3): the
page route is now a *caller* of the model, so a row that renders on the page
and a row the API serves can only differ if the route re-derived something.
"""

import re

import pytest
from fastapi.testclient import TestClient

from app.auth_context import build_auth_context
from app.library_model import LibraryQuery, build_library_model

_ROW_ID_RE = re.compile(r'data-lib-id="([^"]+)"')


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(seeded_app)


def test_page_rows_equal_model_rows_for_the_same_user(client, seeded_users, seeded_tokens):
    html = client.get("/library", headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).text
    page_ids = set(_ROW_ID_RE.findall(html))
    model = build_library_model(build_auth_context(seeded_users["member"]), LibraryQuery(), conn=None)
    assert page_ids == {row["id"] for row in model["rows"]}
```

If `library.html` rows carry a different id attribute, read the row macro (`grep -n "data-lib" app/web/templates/library.html | head`) and use the real one; do not add markup for the test.

- [ ] **Step 10: Run it, then run the existing Library page suite**

Run: `.venv/bin/pytest tests/test_library_page_api_parity.py tests/test_web_library.py tests/test_web_library_files_folders.py tests/test_web_library_memory_band.py -v`
Expected: PASS — the extraction is behaviour-preserving, so every pre-existing Library test must still pass unchanged.

- [ ] **Step 11: Commit**

```bash
git add app/auth_context.py app/library_model.py app/web/router.py tests/test_auth_context.py tests/test_library_model.py tests/test_library_page_api_parity.py
git commit -m "refactor(library): extract build_library_model with an explicit AuthContext"
```

---

### Task 2: `GET /api/library` + `agnes library list`

**Files:**
- Create: `app/cursor.py`, `app/api/library.py`, `cli/commands/library.py`
- Modify: `app/main.py` (router registration), `cli/main.py` (`app.add_typer(library_app, name="library")`), `app/library_model.py` (wire the cursor)
- Test: `tests/test_api_library.py`, `tests/test_cli_library.py`

**Interfaces:**
- Consumes: `app.auth_context.{AuthContext, build_auth_context}`, `app.library_model.{LibraryQuery, build_library_model, LIBRARY_DISPATCH}` (Task 1).
- Produces:
  - `app.cursor.encode_cursor(offset: int) -> str` / `app.cursor.decode_cursor(cursor: str | None) -> int` (raises `ValueError` on a malformed cursor).
  - `app.api.library.serialize_library_row(row: dict) -> dict` — the wire row of spec §5.1 and the ONLY place a field leaves the server.
  - `app.api.library.serialize_library_model(model: dict, auth: AuthContext) -> dict` — the full response body.
  - `cli.commands.library.library_app` (Typer), command `list`.

- [ ] **Step 1: Write the failing endpoint test**

```python
# tests/test_api_library.py
"""GET /api/library — the normative Library wire shape (spec §5.1)."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(seeded_app)


def _get(client, token, **params):
    r = client.get("/api/library", params=params, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    return r.json()


def test_top_level_shape(client, seeded_tokens):
    body = _get(client, seeded_tokens["member"])
    assert set(body) >= {"generated_for", "definitions", "counts", "tabs", "next_cursor"}
    assert set(body["generated_for"]) == {"account_id", "instance_id", "credential"}
    assert set(body["definitions"]) == {"semantic_models", "metrics", "glossary_terms", "browse_path"}
    assert set(body["counts"]) == {"knowledge", "capabilities", "in_stack"}


def test_row_shape_is_the_spec_row(client, seeded_tokens):
    body = _get(client, seeded_tokens["member"])
    rows = [r for t in body["tabs"] for s in t["sections"] for r in s["rows"]]
    assert rows, "seeded member should see at least one Library row"
    for row in rows:
        assert set(row) == {
            "key", "kind", "id", "backing", "name", "description",
            "owner", "sharing", "access", "detail_path",
        }


def test_serializer_strips_session_only_fields(client, seeded_tokens):
    body = _get(client, seeded_tokens["member"])
    raw = repr(body)
    for leaked in ("search", "stack_endpoint", "extra_search", "owner_key", "age_buckets"):
        assert leaked not in raw, f"{leaked} is a page-only field and must not leave the server"


def test_tab_filter_restricts_the_response(client, seeded_tokens):
    body = _get(client, seeded_tokens["member"], tab="capabilities")
    assert [t["key"] for t in body["tabs"]] == ["capabilities"]


def test_a_malformed_cursor_is_a_typed_400(client, seeded_tokens):
    r = client.get("/api/library", params={"cursor": "not-a-cursor"},
                   headers={"Authorization": f"Bearer {seeded_tokens['member']}"})
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_cursor"
```

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_api_library.py -v`
Expected: FAIL — every test 404s (`assert 404 == 200`), because `/api/library` is not registered.

- [ ] **Step 3: Implement the cursor helper**

```python
# app/cursor.py
"""Opaque offset cursors for paged reads (Library rows, conversations).

Opaque on purpose: the value is ours to change (offset today, a keyset
tomorrow) without a client that stored one breaking, and a client that
builds its own cannot skip the validation the decoder does.
"""

from __future__ import annotations

import base64

_PREFIX = "o:"


def encode_cursor(offset: int) -> str:
    if offset < 0:
        raise ValueError("offset must not be negative")
    return base64.urlsafe_b64encode(f"{_PREFIX}{offset}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> int:
    """Offset for `cursor`, or 0 when it is absent. Raises ValueError on junk."""
    if not cursor:
        return 0
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
    except Exception as exc:  # noqa: BLE001 - one typed failure for every junk shape
        raise ValueError("malformed cursor") from exc
    if not raw.startswith(_PREFIX):
        raise ValueError("malformed cursor")
    offset = int(raw[len(_PREFIX) :])
    if offset < 0:
        raise ValueError("malformed cursor")
    return offset
```

- [ ] **Step 4: Implement `app/api/library.py` (list route + serializer)**

```python
"""Library over REST — the same model the /library page renders.

Spec: docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md §5.1.
The serializer below is the ONE place that decides what leaves the server
(spec §2.3): `build_library_model` returns a page model carrying template-only
fields (search blobs, endpoints, facet keys), and an allowlist — never a
blocklist — is what keeps a PAT caller from receiving them.
"""

from __future__ import annotations

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.auth.dependencies import get_current_user
from app.auth_context import build_auth_context
from app.cursor import decode_cursor
from app.library_model import (
    LIBRARY_DEFAULT_PAGE_SIZE,
    LIBRARY_MAX_PAGE_SIZE,
    LibraryQuery,
    build_library_model,
)
from app.web.router import _get_db

router = APIRouter(prefix="/api/library", tags=["library"])

#: Row fields that may leave the server, in the spec's order.
_ROW_FIELDS = ("key", "kind", "id", "backing", "name", "description", "owner", "sharing", "access", "detail_path")


def serialize_library_row(row: dict) -> dict:
    out = {k: row.get(k) for k in _ROW_FIELDS}
    # `name`/`description` are the wire names for the model's `title`/`description`.
    out["name"] = row.get("name") or row.get("title") or ""
    out["description"] = row.get("description") or ""
    return out


def serialize_library_model(model: dict, auth, *, instance_id: str) -> dict:
    return {
        "generated_for": {
            "account_id": auth.account_id,
            "instance_id": instance_id,
            "credential": auth.credential,
        },
        "definitions": model["definitions"],
        "counts": model["counts"],
        "tabs": [
            {
                "key": tab["key"],
                "label": tab["label"],
                "sections": [
                    {
                        "key": s["key"],
                        "label": s["label"],
                        "lede": s.get("hint", ""),
                        "total": s["total"],
                        "rows": [serialize_library_row(r) for r in s["rows"]],
                    }
                    for s in tab["sections"]
                ],
            }
            for tab in model["tabs"]
        ],
        "next_cursor": model.get("next_cursor"),
    }


@router.get("")
async def get_library(
    request: Request,
    tab: str | None = Query(None, description="knowledge | capabilities"),
    section: str | None = Query(None, description="Section key, e.g. data_package"),
    q: str = Query("", alias="query", description="Server-side search over the caller's rows"),
    filter_: list[str] = Query(default_factory=list, alias="filter"),
    sort: str | None = Query(None),
    in_stack: bool = Query(False),
    limit: int = Query(LIBRARY_DEFAULT_PAGE_SIZE, ge=1, le=LIBRARY_MAX_PAGE_SIZE),
    cursor: str | None = Query(None),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The caller's Library — the same rows /library renders, for the same
    authorization context."""
    try:
        decode_cursor(cursor)
    except ValueError:
        raise HTTPException(400, detail={"error": "invalid_cursor",
                                         "message": "Cursor not recognized. Re-run without --cursor."})
    auth = build_auth_context(user, request=request, conn=conn)
    model = build_library_model(
        auth,
        LibraryQuery(tab=tab, section=section, query=q, filters=tuple(filter_),
                     sort=sort, in_stack=in_stack, limit=limit, cursor=cursor),
        conn,
    )
    from app.instance_config import get_instance_id

    return serialize_library_model(model, auth, instance_id=get_instance_id())
```

`get_instance_id()` may not exist — check `grep -n "instance_id" app/instance_config.py`. If it does not, add one that returns the configured instance identifier (`instance.id` in `instance.yaml`) and **fails fast with a clear error when unset** (no invented default), then reuse it in Task 7. Register the router in `app/main.py` beside the other `/api` routers.

Wire paging in `build_library_model`: after the section assembly, slice the flattened row list by `decode_cursor(query.cursor)` and `query.limit`, set each section's `total` from the unsliced count, and set `next_cursor = encode_cursor(offset + limit)` when more remain, else `None`.

- [ ] **Step 5: Run the endpoint test**

Run: `.venv/bin/pytest tests/test_api_library.py -v`
Expected: PASS (5 passed)

- [ ] **Step 6: Write the failing CLI test**

```python
# tests/test_cli_library.py
"""agnes library — the façade over the same server model (spec §5.1)."""

import json

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


def test_list_json_is_the_server_body_verbatim(monkeypatch):
    body = {"generated_for": {"account_id": "u1", "instance_id": "i1", "credential": "stack_pat"},
            "definitions": {"semantic_models": 0, "metrics": 0, "glossary_terms": 0, "browse_path": "/semantic-layer"},
            "counts": {"knowledge": 1, "capabilities": 0, "in_stack": 1},
            "tabs": [{"key": "knowledge", "label": "Knowledge", "sections": [
                {"key": "data_package", "label": "Data packages", "lede": "", "total": 1, "rows": [
                    {"key": "data_package:crm", "kind": "data_package", "id": "crm", "name": "CRM",
                     "description": "", "backing": {"service": "stack", "type": "data_package"},
                     "owner": {"kind": "workspace", "label": "Your workspace", "name": None, "is_me": False},
                     "sharing": {"kind": "everyone", "label": "Everyone"},
                     "access": {"member": True, "requirement": "required", "label": "Your agents use this",
                                "actions": {"add": {"available": False, "reason": "already_member", "label": None},
                                            "remove": {"available": False, "reason": "required_by_admin",
                                                       "label": "Required by your admin"}}},
                     "detail_path": "/library/crm"}]}]}],
            "next_cursor": None}
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **params: body)
    result = runner.invoke(app, ["library", "list", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == body


def test_list_passes_every_filter_through(monkeypatch):
    seen = {}

    def _fake(path, **params):
        seen.update({"path": path, **params})
        return {"tabs": [], "counts": {}, "definitions": {}, "next_cursor": None,
                "generated_for": {"account_id": "", "instance_id": "", "credential": "session"}}

    monkeypatch.setattr("cli.commands.library.api_get_json", _fake)
    runner.invoke(app, ["library", "list", "--tab", "capabilities", "--section", "plugin",
                        "--query", "sales", "--filter", "not_added", "--sort", "name_asc",
                        "--in-stack", "--limit", "5", "--json"])
    assert seen["path"] == "/api/library"
    assert seen["tab"] == "capabilities" and seen["section"] == "plugin"
    assert seen["query"] == "sales" and seen["filter"] == ["not_added"]
    assert seen["sort"] == "name_asc" and seen["in_stack"] is True and seen["limit"] == 5


def test_human_output_names_the_sections_and_counts(monkeypatch):
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **params: {
        "generated_for": {"account_id": "u1", "instance_id": "i1", "credential": "session"},
        "definitions": {"semantic_models": 1, "metrics": 2, "glossary_terms": 3, "browse_path": "/semantic-layer"},
        "counts": {"knowledge": 1, "capabilities": 0, "in_stack": 1},
        "tabs": [{"key": "knowledge", "label": "Knowledge", "sections": [
            {"key": "data_package", "label": "Data packages", "lede": "", "total": 1, "rows": [
                {"key": "data_package:crm", "kind": "data_package", "id": "crm", "name": "CRM",
                 "description": "", "backing": {"service": "stack", "type": "data_package"},
                 "owner": {"kind": "workspace", "label": "Your workspace", "name": None, "is_me": False},
                 "sharing": {"kind": "everyone", "label": "Everyone"},
                 "access": {"member": True, "requirement": "required", "label": "Your agents use this",
                            "actions": {"add": {"available": False, "reason": "already_member", "label": None},
                                        "remove": {"available": False, "reason": "required_by_admin",
                                                   "label": "Required by your admin"}}},
                 "detail_path": "/library/crm"}]}]}],
        "next_cursor": None})
    result = runner.invoke(app, ["library", "list"])
    assert "Data packages" in result.stdout
    assert "CRM" in result.stdout
    assert "Your agents use this" in result.stdout
```

- [ ] **Step 7: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_cli_library.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'cli.commands.library'`

- [ ] **Step 8: Implement `cli/commands/library.py` (list only)**

```python
"""`agnes library` — the unified Library view, as the web shows it.

A façade (spec §5.1, decision 5): `agnes stack`, `agnes marketplace`,
`agnes my-stack` and `agnes catalog` stay exactly as they are and remain the
specialist commands. This wraps the SAME server services through
`GET /api/library` — it never shells out to another CLI command.
"""

from __future__ import annotations

import json as json_lib

import typer

from cli.v2_client import V2ClientError, api_get_json

library_app = typer.Typer(help="Browse everything your agents can draw on (the web's Library)")

#: Mirrors the server's own page size so `--limit` unset asks for what the
#: page shows; the server clamps anything larger.
DEFAULT_LIMIT = 50


@library_app.command("list")
def library_list(
    query: str = typer.Option("", "--query", help="Search the caller's Library rows server-side"),
    tab: str | None = typer.Option(None, "--tab", help="knowledge | capabilities"),
    section: str | None = typer.Option(None, "--section", help="Section key, e.g. data_package, plugin"),
    filters: list[str] = typer.Option([], "--filter", help="kind=<k> | not_added | yours | shared (repeatable)"),
    sort: str | None = typer.Option(None, "--sort", help="Sort key (the web's six options)"),
    in_stack: bool = typer.Option(False, "--in-stack", help="Only what your agents already use"),
    limit: int = typer.Option(DEFAULT_LIMIT, "--limit", help="Rows per page"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from a previous page's next_cursor"),
    as_json: bool = typer.Option(False, "--json", help="Emit the server body verbatim"),
):
    """List your Library — Knowledge and Capabilities, as the web groups them."""
    params = {"query": query, "filter": list(filters), "in_stack": in_stack, "limit": limit}
    if tab:
        params["tab"] = tab
    if section:
        params["section"] = section
    if sort:
        params["sort"] = sort
    if cursor:
        params["cursor"] = cursor
    try:
        body = api_get_json("/api/library", **params)
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return
    counts = body.get("counts", {})
    typer.echo(f"Knowledge: {counts.get('knowledge', 0)}   Capabilities: {counts.get('capabilities', 0)}   "
               f"Agents use it: {counts.get('in_stack', 0)}")
    for tab_body in body.get("tabs", []):
        typer.echo(f"\n{tab_body['label']}")
        for sec in tab_body.get("sections", []):
            typer.echo(f"  {sec['label']} ({sec['total']})")
            for row in sec.get("rows", []):
                access = row.get("access", {})
                state = access.get("label") or (access["actions"]["add"].get("label") or "")
                typer.echo(f"    {row['kind']:14s} {row['id']:28s} {row['name']:40.40s} {state}")
    if body.get("next_cursor"):
        typer.echo(f"\nMore rows: agnes library list --cursor {body['next_cursor']}", err=True)
```

Register it in `cli/main.py` next to the other groups:

```python
from cli.commands.library import library_app
...
app.add_typer(library_app, name="library")
```

Add the cross-links the spec requires (§5.1) to the four specialist groups' `help=` strings, e.g. in `cli/commands/stack.py`:

```python
stack_app = typer.Typer(
    help="Manage your stack (data packages + memory domains) — see also `agnes library` for the unified view"
)
```
and the same one-clause addition in `cli/commands/marketplace.py`, `cli/commands/my_stack.py`, `cli/commands/catalog.py`, with `library_app`'s own help naming them back.

- [ ] **Step 9: Run the CLI test**

Run: `.venv/bin/pytest tests/test_cli_library.py -v`
Expected: PASS (3 passed)

- [ ] **Step 10: Commit**

```bash
git add app/cursor.py app/api/library.py app/library_model.py app/main.py cli/commands/library.py cli/commands/stack.py cli/commands/marketplace.py cli/commands/my_stack.py cli/commands/catalog.py cli/main.py tests/test_api_library.py tests/test_cli_library.py
git commit -m "feat(library): GET /api/library and agnes library list"
```

---

### Task 3: `agnes library show <kind> <id>` and its endpoint

**Files:**
- Modify: `app/api/library.py`, `cli/commands/library.py`, `cli/query_hints.py`
- Test: `tests/test_api_library_show.py`, `tests/test_cli_library.py` (extend)

**Interfaces:**
- Consumes: `serialize_library_row`, `LIBRARY_DISPATCH`, `build_library_model` (Tasks 1–2).
- Produces:
  - `GET /api/library/{kind}/{item_id}` → `{"row": <spec row>, "detail": {...}, "access": {...}}`.
  - `app.api.library.build_library_detail(kind: str, item_id: str, auth, conn) -> dict` — the kind's detail model.
  - `cli.query_hints.library_not_found_hint() -> str`.
  - CLI command `agnes library show <kind> <id> [--json]`.

- [ ] **Step 1: Write the failing endpoint test**

```python
# tests/test_api_library_show.py
"""GET /api/library/{kind}/{id} — the detail model the web hero renders."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(seeded_app)


def test_unknown_kind_is_a_typed_404_with_a_hint(client, seeded_tokens):
    r = client.get("/api/library/nonesuch/x", headers={"Authorization": f"Bearer {seeded_tokens['member']}"})
    assert r.status_code == 404
    body = r.json()["detail"]
    assert body["error"] == "not_found"
    assert "agnes library list" in body["message"]


def test_unknown_id_of_a_known_kind_is_also_not_found(client, seeded_tokens):
    r = client.get("/api/library/data_package/does-not-exist",
                   headers={"Authorization": f"Bearer {seeded_tokens['member']}"})
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "not_found"


def test_detail_carries_the_row_and_the_access_block(client, seeded_tokens):
    listing = client.get("/api/library", headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).json()
    rows = [r for t in listing["tabs"] for s in t["sections"] for r in s["rows"]]
    row = rows[0]
    r = client.get(f"/api/library/{row['kind']}/{row['id']}",
                   headers={"Authorization": f"Bearer {seeded_tokens['member']}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["row"]["key"] == row["key"]
    assert body["access"] == row["access"]
    assert isinstance(body["detail"], dict)


def test_plugin_detail_keeps_the_marketplace_detail_fields(client, seeded_tokens, seeded_plugin):
    r = client.get(f"/api/library/plugin/{seeded_plugin['id']}",
                   headers={"Authorization": f"Bearer {seeded_tokens['member']}"})
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    for field in ("version", "tagline", "use_cases", "skills", "agents", "commands", "mcps"):
        assert field in detail, f"`agnes marketplace detail` shows {field}; `library show` must not lose it"
```

`seeded_plugin` may not exist as a fixture — if not, build the plugin row the way `tests/test_marketplace*.py` does and keep the assertion; do not weaken it.

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_api_library_show.py -v`
Expected: FAIL — 404 with FastAPI's default `{"detail": "Not Found"}`, so `r.json()["detail"]["error"]` raises `TypeError: string indices must be integers`.

- [ ] **Step 3: Add the hint**

```python
# cli/query_hints.py — beside issue_not_found_hint()
def library_not_found_hint() -> str:
    """Hint for a `404 not_found` from `agnes library show|add|remove` (spec
    §5.2). One wording for both causes — the kind is wrong, or the id names
    something this caller cannot reach — so the hint can never be used to
    probe for an id's existence."""
    return "Not found. List what you can reach: agnes library list"
```

Add `"library_not_found_hint"` to `__all__`.

- [ ] **Step 4: Implement the endpoint**

```python
# app/api/library.py — appended
_DETAIL_BUILDERS = {
    "plugin": "app.api.marketplace:curated_detail_payload",
    "skill": "app.api.store:entity_detail_payload",
    "agent": "app.api.store:entity_detail_payload",
    "data_package": "app.api.data_packages:package_detail_payload",
    "memory_domain": "app.api.memory:domain_detail_payload",
    "data_app": "app.api.data_apps:app_detail_payload",
    "recipe": "app.api.recipes:recipe_detail_payload",
    "files": "app.api.collections:collection_detail_payload",
}


def _not_found() -> HTTPException:
    from cli.query_hints import library_not_found_hint  # shared wording, one definition

    return HTTPException(404, detail={"error": "not_found", "message": library_not_found_hint()})


def build_library_detail(kind: str, item_id: str, auth, conn) -> dict:
    """The kind's detail model — the same fields the web detail hero renders.

    Resolved through each kind's OWN existing payload builder rather than a
    new query per kind: `agnes marketplace detail` already answers this for a
    plugin, and a second reader of the same row is how the two drift.
    """
    target = _DETAIL_BUILDERS.get(kind)
    if target is None:
        raise _not_found()
    module_path, _, func_name = target.partition(":")
    import importlib

    builder = getattr(importlib.import_module(module_path), func_name)
    detail = builder(item_id, auth.user, conn)
    if detail is None:
        raise _not_found()
    return detail


@router.get("/{kind}/{item_id}")
async def get_library_item(
    kind: str,
    item_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """One Library row plus its kind's detail model and access block."""
    auth = build_auth_context(user, request=request, conn=conn)
    model = build_library_model(auth, LibraryQuery(section=kind, limit=LIBRARY_MAX_PAGE_SIZE), conn)
    match = next((r for r in model["rows"] if r["kind"] == kind and str(r["id"]) == item_id), None)
    if match is None:
        raise _not_found()
    return {
        "row": serialize_library_row(match),
        "detail": build_library_detail(kind, item_id, auth, conn),
        "access": match["access"],
    }
```

The `_DETAIL_BUILDERS` targets are **claims to verify**: for each kind, find the function the web detail route already calls (`grep -n "def .*detail" app/api/marketplace.py app/api/store.py app/api/data_packages.py app/api/data_apps.py app/api/collections.py`) and point at it, extracting a plain payload function from the route handler where the route is the only caller. Never duplicate a detail query.

- [ ] **Step 5: Run the endpoint test**

Run: `.venv/bin/pytest tests/test_api_library_show.py -v`
Expected: PASS (4 passed)

- [ ] **Step 6: Add the CLI command**

```python
# cli/commands/library.py — appended
@library_app.command("show")
def library_show(
    kind: str = typer.Argument(..., help="data_package | memory_domain | files | data_app | recipe | skill | plugin | agent"),
    item_id: str = typer.Argument(..., help="The row id from `agnes library list`"),
    as_json: bool = typer.Option(False, "--json", help="Emit the server body verbatim"),
):
    """Show one Library row — its detail fields and what your agents can do with it."""
    try:
        body = api_get_json(f"/api/library/{kind}/{item_id}")
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return
    row, detail, access = body["row"], body.get("detail", {}), body.get("access", {})
    typer.echo(f"{row['name']}  [{row['kind']}/{row['id']}]")
    if row.get("description"):
        typer.echo(row["description"])
    typer.echo(f"Owner   : {row['owner'].get('label') or '-'}")
    typer.echo(f"Sharing : {row['sharing'].get('label') or '-'}")
    typer.echo(f"Access  : {access.get('label') or access['actions']['add'].get('label') or '-'}")
    for key, value in detail.items():
        if isinstance(value, (str, int, float)) and str(value).strip():
            typer.echo(f"{key:14s}: {value}")
        elif isinstance(value, list) and value:
            typer.echo(f"{key:14s}: {len(value)}")
```

`V2ClientError.__str__` already renders the typed body through `cli/error_render.py`, so the `not_found` hint reaches the terminal without extra code — confirm by eye in the test below.

- [ ] **Step 7: Extend the CLI test and run**

```python
# tests/test_cli_library.py — appended
def test_show_json_is_the_server_body(monkeypatch):
    body = {"row": {"key": "plugin:sales", "kind": "plugin", "id": "sales", "name": "Sales",
                    "description": "", "backing": {"service": "marketplace", "type": "plugin"},
                    "owner": {"kind": "workspace", "label": "Your workspace", "name": None, "is_me": False},
                    "sharing": {"kind": "everyone", "label": "Everyone"},
                    "access": {"member": False, "requirement": "available", "label": None,
                               "actions": {"add": {"available": True, "reason": None, "label": "Add to my agents"},
                                           "remove": {"available": False, "reason": "not_member", "label": None}}},
                    "detail_path": "/library/sales"},
            "detail": {"version": "1.2.0", "tagline": "t", "use_cases": [], "skills": [],
                       "agents": [], "commands": [], "mcps": []},
            "access": {"member": False, "requirement": "available", "label": None,
                       "actions": {"add": {"available": True, "reason": None, "label": "Add to my agents"},
                                   "remove": {"available": False, "reason": "not_member", "label": None}}}}
    monkeypatch.setattr("cli.commands.library.api_get_json", lambda path, **p: body)
    result = runner.invoke(app, ["library", "show", "plugin", "sales", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == body


def test_show_not_found_prints_the_hint(monkeypatch):
    from cli.v2_client import V2ClientError

    def _raise(path, **p):
        raise V2ClientError(status_code=404,
                            body={"detail": {"error": "not_found",
                                             "message": "Not found. List what you can reach: agnes library list"}})

    monkeypatch.setattr("cli.commands.library.api_get_json", _raise)
    result = runner.invoke(app, ["library", "show", "plugin", "nope"])
    assert result.exit_code == 1
    assert "agnes library list" in result.stdout + result.stderr
```

Run: `.venv/bin/pytest tests/test_cli_library.py -v`
Expected: PASS (5 passed)

- [ ] **Step 8: Commit**

```bash
git add app/api/library.py cli/commands/library.py cli/query_hints.py tests/test_api_library_show.py tests/test_cli_library.py
git commit -m "feat(library): library show endpoint and CLI command"
```

---

### Task 4: `agnes library add|remove` with the dispatch table

**Files:**
- Modify: `app/api/library.py`, `cli/commands/library.py`, `src/audit_events.py`, `src/audit_posture.py`
- Test: `tests/test_api_library_membership.py`, `tests/test_cli_library.py` (extend)

**Interfaces:**
- Consumes: `LIBRARY_DISPATCH`, reason constants, `serialize_library_row`, `build_library_detail` (Tasks 1–3).
- Produces:
  - `POST /api/library/{kind}/{item_id}/membership` → `{"row": <spec row>}` (201 on a change, 200 when already a member).
  - `DELETE /api/library/{kind}/{item_id}/membership` → `{"row": <spec row>}`.
  - Audit actions `library.membership_added`, `library.membership_removed`.
  - CLI commands `agnes library add <kind> <id> [--json]`, `agnes library remove <kind> <id> [--json]`.

- [ ] **Step 1: Write the failing membership test**

```python
# tests/test_api_library_membership.py
"""Library add/remove — dispatch, re-authorization, typed refusals (spec §5.2)."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(seeded_app)


def _hdr(token):
    return {"Authorization": f"Bearer {token}"}


def test_add_returns_the_authoritative_row(client, seeded_tokens, addable_library_row):
    row = addable_library_row
    r = client.post(f"/api/library/{row['kind']}/{row['id']}/membership", headers=_hdr(seeded_tokens["member"]))
    assert r.status_code in (200, 201), r.text
    out = r.json()["row"]
    assert out["access"]["member"] is True
    assert out["access"]["actions"]["add"]["reason"] == "already_member"


def test_remove_returns_the_authoritative_row(client, seeded_tokens, addable_library_row):
    row = addable_library_row
    client.post(f"/api/library/{row['kind']}/{row['id']}/membership", headers=_hdr(seeded_tokens["member"]))
    r = client.delete(f"/api/library/{row['kind']}/{row['id']}/membership", headers=_hdr(seeded_tokens["member"]))
    assert r.status_code == 200, r.text
    assert r.json()["row"]["access"]["member"] is False


def test_unsupported_kind_is_a_typed_refusal_carrying_the_rows_reason(client, seeded_tokens, seeded_data_app):
    r = client.post(f"/api/library/data_app/{seeded_data_app['slug']}/membership", headers=_hdr(seeded_tokens["member"]))
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["error"] == "unsupported_action"
    assert detail["reason"] == "unsupported_kind"


def test_unknown_id_is_not_found_with_the_hint(client, seeded_tokens):
    r = client.post("/api/library/data_package/nope/membership", headers=_hdr(seeded_tokens["member"]))
    assert r.status_code == 404
    assert "agnes library list" in r.json()["detail"]["message"]


def test_removing_a_required_membership_is_refused_with_its_reason(client, seeded_tokens, required_library_row):
    r = client.delete(f"/api/library/{required_library_row['kind']}/{required_library_row['id']}/membership",
                      headers=_hdr(seeded_tokens["member"]))
    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "required_by_admin"
```

Add the three fixtures (`addable_library_row`, `required_library_row`, `seeded_data_app`) at the top of this file by reading `/api/library` for the seeded member and picking the first row whose `access.actions.add.available` / `access.actions.remove.reason == "required_by_admin"` / `kind == "data_app"` matches; skip with a clear message if the seed has no such row.

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_api_library_membership.py -v`
Expected: FAIL — `assert 405 in (200, 201)` (the path exists for GET only).

- [ ] **Step 3: Catalog the two audit actions**

```python
# src/audit_events.py — in the CATALOG, beside the stack.* block
    "library.membership_added": AuditEvent(
        "library.membership_added",
        "mutation",
        "A caller added a Library row to their agents' stack through the unified Library surface.",
    ),
    "library.membership_removed": AuditEvent(
        "library.membership_removed",
        "mutation",
        "A caller removed a Library row from their agents' stack through the unified Library surface.",
    ),
```

- [ ] **Step 4: Implement the membership routes**

```python
# app/api/library.py — appended
from app.library_model import (
    REASON_ADMIN_ONLY,
    REASON_ALREADY_MEMBER,
    REASON_NOT_MEMBER,
    REASON_REQUIRED_BY_ADMIN,
    REASON_UNSUPPORTED_KIND,
)


def _refuse(reason: str) -> HTTPException:
    """The one refusal shape for an action this row does not offer (spec §5.2)."""
    return HTTPException(
        409,
        detail={
            "error": "unsupported_action",
            "reason": reason,
            "message": "This row does not offer that action. See `access.actions` in `agnes library show`.",
        },
    )


def _resolve_row(kind: str, item_id: str, auth, conn) -> dict:
    model = build_library_model(auth, LibraryQuery(section=kind, limit=LIBRARY_MAX_PAGE_SIZE), conn)
    match = next((r for r in model["rows"] if r["kind"] == kind and str(r["id"]) == item_id), None)
    if match is None:
        raise _not_found()
    return match


@router.post("/{kind}/{item_id}/membership")
async def add_library_membership(
    kind: str,
    item_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Add a Library row to the caller's default agent's stack.

    Dispatches per `LIBRARY_DISPATCH` to the SAME service the specialist
    endpoint uses, then RE-READS the row and returns the authoritative result
    — never the request's own optimistic guess (spec §5.2).
    """
    auth = build_auth_context(user, request=request, conn=conn)
    row = _resolve_row(kind, item_id, auth, conn)
    add = row["access"]["actions"]["add"]
    if not add["available"]:
        if add["reason"] == REASON_ALREADY_MEMBER:
            return {"row": serialize_library_row(row)}
        raise _refuse(add["reason"] or REASON_UNSUPPORTED_KIND)
    _dispatch_membership(kind, item_id, auth, conn, adding=True)
    from src.audit_events import log_safe

    log_safe(user_id=auth.account_id, action="library.membership_added",
             params={"kind": kind, "id": item_id}, result="success")
    return {"row": serialize_library_row(_resolve_row(kind, item_id, auth, conn))}
```

`DELETE` is the mirror image: `remove["available"]` gates it, `REASON_NOT_MEMBER` returns the row unchanged (idempotent), any other reason raises `_refuse`, and the audit action is `library.membership_removed`.

`_dispatch_membership(kind, item_id, auth, conn, *, adding)` calls the in-process service each dispatch-table row names — `app.api.stack`'s subscribe/unsubscribe helpers, `app.api.stack`'s artefact add/remove, the marketplace install/uninstall service — **never over HTTP and never by shelling out**. Extract a plain function from each route handler where the handler is the only caller. Confirm the real names first: `grep -n "def " app/api/stack.py | sed -n 1,40p`.

- [ ] **Step 5: Declare the audit posture**

```python
# src/audit_posture.py — POSTURE, in an `# -- app.api.library --` block
    "POST /api/library/{kind}/{item_id}/membership": "library.membership_added",
    "DELETE /api/library/{kind}/{item_id}/membership": "library.membership_removed",
```

```python
# src/audit_posture.py — READ_POSTURE, same block
    # The caller's own inventory, in the shape the page already renders for
    # them — the same self-scoped read `/api/stack/browse` carries.
    "GET /api/library": "exempt:self",
    "GET /api/library/{kind}/{item_id}": "exempt:self",
```

- [ ] **Step 6: Run the membership + audit tests**

Run: `.venv/bin/pytest tests/test_api_library_membership.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py -v`
Expected: PASS

- [ ] **Step 7: Add the CLI commands and extend the CLI test**

```python
# cli/commands/library.py — appended
from cli.v2_client import api_delete, api_post_json


def _membership(kind: str, item_id: str, *, adding: bool, as_json: bool) -> None:
    path = f"/api/library/{kind}/{item_id}/membership"
    try:
        body = api_post_json(path, {}) if adding else api_delete(path)
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return
    row = body["row"]
    state = "your agents use this" if row["access"]["member"] else "not in your agents' stack"
    typer.echo(f"{row['name']} [{row['kind']}/{row['id']}] — {state}")


@library_app.command("add")
def library_add(
    kind: str = typer.Argument(..., help="Row kind from `agnes library list`"),
    item_id: str = typer.Argument(..., help="Row id from `agnes library list`"),
    as_json: bool = typer.Option(False, "--json", help="Emit the resulting row as JSON"),
):
    """Add a Library row to what your agents can use."""
    _membership(kind, item_id, adding=True, as_json=as_json)


@library_app.command("remove")
def library_remove(
    kind: str = typer.Argument(..., help="Row kind from `agnes library list`"),
    item_id: str = typer.Argument(..., help="Row id from `agnes library list`"),
    as_json: bool = typer.Option(False, "--json", help="Emit the resulting row as JSON"),
):
    """Remove a Library row from what your agents can use."""
    _membership(kind, item_id, adding=False, as_json=as_json)
```

```python
# tests/test_cli_library.py — appended
def test_add_prints_the_resulting_state(monkeypatch):
    row = {"key": "plugin:sales", "kind": "plugin", "id": "sales", "name": "Sales", "description": "",
           "backing": {"service": "marketplace", "type": "plugin"},
           "owner": {"kind": "me", "label": "You", "name": None, "is_me": True},
           "sharing": {"kind": "private", "label": "Private"},
           "access": {"member": True, "requirement": "available", "label": "Your agents use this",
                      "actions": {"add": {"available": False, "reason": "already_member", "label": None},
                                  "remove": {"available": True, "reason": None, "label": "Remove"}}},
           "detail_path": "/library/sales"}
    monkeypatch.setattr("cli.commands.library.api_post_json", lambda path, payload: {"row": row})
    result = runner.invoke(app, ["library", "add", "plugin", "sales"])
    assert result.exit_code == 0
    assert "your agents use this" in result.stdout


def test_unsupported_action_is_reported_not_swallowed(monkeypatch):
    from cli.v2_client import V2ClientError

    def _raise(path, payload):
        raise V2ClientError(status_code=409,
                            body={"detail": {"error": "unsupported_action", "reason": "unsupported_kind",
                                             "message": "This row does not offer that action."}})

    monkeypatch.setattr("cli.commands.library.api_post_json", _raise)
    result = runner.invoke(app, ["library", "add", "data_app", "reports"])
    assert result.exit_code == 1
    assert "unsupported" in (result.stdout + result.stderr).lower()
```

Run: `.venv/bin/pytest tests/test_cli_library.py -v`
Expected: PASS (7 passed)

- [ ] **Step 8: Commit**

```bash
git add app/api/library.py cli/commands/library.py src/audit_events.py src/audit_posture.py tests/test_api_library_membership.py tests/test_cli_library.py
git commit -m "feat(library): membership add/remove with the dispatch table and typed refusals"
```

---

### Task 5: Conversation commands (spec §5.3)

**Files:**
- Modify: `app/api/chat.py:254-292` (`list_sessions`), `cli/commands/chat.py`, `src/audit_posture.py`
- Test: `tests/test_api_chat_sessions_paging.py`, `tests/test_cli_chat_sessions.py`

**Interfaces:**
- Consumes: `app.cursor.{encode_cursor, decode_cursor}` (Task 2).
- Produces:
  - `GET /api/chat/sessions?archived=&all=&limit=&cursor=` → `{"sessions": [...], "next_cursor": str | None}` **plus** the legacy bare-array shape preserved when no new parameter is passed (backward compatibility, spec §8).
  - Each row gains guaranteed `pinned: bool` and `archived: bool`.
  - CLI: `agnes chat sessions [--archived] [--all] [--limit] [--cursor] [--json]`, `agnes chat pin|unpin|rename|archive|unarchive|delete`, `agnes chat files <id>`, `agnes chat files download <id> <file-id> [--to]`, `agnes chat transcript <id> [--json]`.
  - `cli.commands.chat.render_transcript(messages: list[dict]) -> str` — the markdown layout the web's Copy transcript produces.

- [ ] **Step 1: Write the failing listing test**

```python
# tests/test_api_chat_sessions_paging.py
"""GET /api/chat/sessions — archived filter, paging, guaranteed flags (spec §5.3)."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(seeded_app)


def _hdr(token):
    return {"Authorization": f"Bearer {token}"}


def test_legacy_callers_still_get_a_bare_array(client, seeded_tokens):
    r = client.get("/api/chat/sessions", headers=_hdr(seeded_tokens["member"]))
    assert r.status_code == 200
    assert isinstance(r.json(), list), "the web rail reads a bare array; that shape is frozen"


def test_every_row_carries_pinned_and_archived(client, seeded_tokens):
    rows = client.get("/api/chat/sessions", headers=_hdr(seeded_tokens["member"])).json()
    for row in rows:
        assert isinstance(row["pinned"], bool)
        assert isinstance(row["archived"], bool)


def test_limit_switches_to_the_paged_envelope(client, seeded_tokens):
    body = client.get("/api/chat/sessions", params={"limit": 1}, headers=_hdr(seeded_tokens["member"])).json()
    assert set(body) == {"sessions", "next_cursor"}
    assert len(body["sessions"]) <= 1


def test_archived_only_and_all_are_distinct_views(client, seeded_tokens, archived_session):
    live = client.get("/api/chat/sessions", params={"limit": 50}, headers=_hdr(seeded_tokens["member"])).json()
    arch = client.get("/api/chat/sessions", params={"limit": 50, "archived": True},
                      headers=_hdr(seeded_tokens["member"])).json()
    every = client.get("/api/chat/sessions", params={"limit": 50, "all": True},
                       headers=_hdr(seeded_tokens["member"])).json()
    ids = lambda b: {s["id"] for s in b["sessions"]}
    assert archived_session["id"] not in ids(live)
    assert ids(arch) == {archived_session["id"]} | (ids(arch) & ids(every))
    assert ids(live) | ids(arch) == ids(every)


def test_pinned_rows_lead_the_default_order(client, seeded_tokens, pinned_session):
    body = client.get("/api/chat/sessions", params={"limit": 50}, headers=_hdr(seeded_tokens["member"])).json()
    assert body["sessions"][0]["id"] == pinned_session["id"]
```

Create `archived_session` / `pinned_session` fixtures in this file by POSTing `/api/chat/sessions` then PUTting `/archived` and `/pin`.

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_api_chat_sessions_paging.py -v`
Expected: FAIL — `test_every_row_carries_pinned_and_archived` raises `KeyError: 'archived'`; the paging tests fail with `AttributeError: 'list' object has no attribute ...`.

- [ ] **Step 3: Extend the listing route**

```python
# app/api/chat.py — replacing the body of list_sessions
#: Page size when a caller asks for paging at all. Named because the desktop's
#: rail and the /chats page both ask for a page, and a literal in two places
#: is how they come to disagree about what "a page" is.
SESSIONS_DEFAULT_PAGE_SIZE = 50
SESSIONS_MAX_PAGE_SIZE = 200


@router.get("/sessions")
async def list_sessions(
    request: Request,
    archived: bool = Query(False, description="Only archived conversations"),
    all_: bool = Query(False, alias="all", description="Archived and live together"),
    limit: int | None = Query(None, ge=1, le=SESSIONS_MAX_PAGE_SIZE),
    cursor: str | None = Query(None),
    user: dict = Depends(require_chat_access),
):
    """The caller's conversations, pinned first then by last message.

    Shape contract (spec §8, backward compatible across one minor version):
    a call with NO new parameter returns the historical bare array the web
    rail reads; any of `archived`/`all`/`limit`/`cursor` opts into the paged
    envelope `{"sessions": [...], "next_cursor": ...}`.
    """
    _reject_restricted_principal(user, "list conversations")
    repo = _get_repo(request)
    rows = repo.list_sessions(user["email"], include_archived=archived or all_)
    if archived and not all_:
        rows = [s for s in rows if s.archived]
    projected = [_session_row(s) for s in rows]
    paged = archived or all_ or limit is not None or cursor is not None
    if not paged:
        return projected
    try:
        offset = decode_cursor(cursor)
    except ValueError:
        raise HTTPException(400, detail={"error": "invalid_cursor",
                                         "message": "Cursor not recognized. Re-run without --cursor."})
    size = limit or SESSIONS_DEFAULT_PAGE_SIZE
    page = projected[offset : offset + size]
    more = offset + size < len(projected)
    return {"sessions": page, "next_cursor": encode_cursor(offset + size) if more else None}
```

`_session_row(s)` is the existing projection dict lifted into a module function, with one line added — `"archived": bool(s.archived)` — and `"pinned"` kept as-is. Import `decode_cursor`/`encode_cursor` from `app.cursor`.

- [ ] **Step 4: Run the listing test**

Run: `.venv/bin/pytest tests/test_api_chat_sessions_paging.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: Write the failing CLI conversation test**

```python
# tests/test_cli_chat_sessions.py
"""agnes chat — conversation commands over the existing session routes (spec §5.3)."""

import json

from typer.testing import CliRunner

from cli.main import app
from cli.commands.chat import render_transcript

runner = CliRunner()

_ROW = {"id": "c1", "title": "Q3 revenue", "pinned": False, "archived": False,
        "message_count": 4, "agent_id": None, "last_message_at": "2026-09-15T10:00:00+00:00"}


def test_sessions_json_emits_the_envelope(monkeypatch):
    monkeypatch.setattr("cli.commands.chat.api_get_json",
                        lambda path, **p: {"sessions": [_ROW], "next_cursor": None})
    result = runner.invoke(app, ["chat", "sessions", "--limit", "10", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["sessions"][0]["id"] == "c1"


def test_pin_returns_the_updated_row(monkeypatch):
    monkeypatch.setattr("cli.commands.chat.api_put_json", lambda path, payload: {**_ROW, "pinned": True})
    result = runner.invoke(app, ["chat", "pin", "c1", "--json"])
    assert json.loads(result.stdout)["pinned"] is True


def test_permanent_delete_requires_confirmation_outside_json(monkeypatch):
    calls = []
    monkeypatch.setattr("cli.commands.chat.api_delete", lambda path: calls.append(path) or {})
    result = runner.invoke(app, ["chat", "delete", "c1", "--permanent"], input="n\n")
    assert calls == [], "a declined confirmation must not delete"
    assert result.exit_code == 1


def test_permanent_delete_skips_the_prompt_under_json(monkeypatch):
    calls = []
    monkeypatch.setattr("cli.commands.chat.api_delete", lambda path: calls.append(path) or {})
    result = runner.invoke(app, ["chat", "delete", "c1", "--permanent", "--json"])
    assert calls == ["/api/chat/sessions/c1/permanent"]
    assert result.exit_code == 0


def test_transcript_is_the_web_copy_layout():
    md = render_transcript([
        {"role": "user", "content": "What was Q3 revenue?", "created_at": "2026-09-15T10:00:00+00:00"},
        {"role": "assistant", "content": "It was up 12%.", "created_at": "2026-09-15T10:00:04+00:00"},
    ])
    assert md.splitlines()[0].startswith("**You**")
    assert "What was Q3 revenue?" in md
    assert "**Agnes**" in md
    assert "It was up 12%." in md


def test_transcript_pages_until_the_server_stops(monkeypatch):
    pages = [
        {"messages": [{"role": "user", "content": "a", "created_at": "t"}], "next_cursor": "c2"},
        {"messages": [{"role": "assistant", "content": "b", "created_at": "t"}], "next_cursor": None},
    ]
    monkeypatch.setattr("cli.commands.chat.api_get_json", lambda path, **p: pages.pop(0))
    result = runner.invoke(app, ["chat", "transcript", "c1", "--json"])
    assert len(json.loads(result.stdout)["messages"]) == 2, "transcript is never capped (spec §5.3)"
```

Read `GET /api/chat/sessions/{chat_id}/messages` (`app/api/chat.py:799`) first and match the real paging field names in `test_transcript_pages_until_the_server_stops`; if it pages by `before`/`offset` rather than a cursor, follow that field and keep the assertion.

- [ ] **Step 6: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_cli_chat_sessions.py -v`
Expected: FAIL with `ImportError: cannot import name 'render_transcript' from 'cli.commands.chat'`

- [ ] **Step 7: Implement the CLI commands**

```python
# cli/commands/chat.py — appended
#: How the web's "Copy transcript" lays a thread out. One definition, because
#: the desktop copies what this produces and a second layout would mean two
#: different documents called the same thing.
_SPEAKER = {"user": "**You**", "assistant": "**Agnes**"}


def render_transcript(messages: list[dict]) -> str:
    """The whole thread as markdown, in the web's Copy-transcript layout."""
    out: list[str] = []
    for msg in messages:
        speaker = _SPEAKER.get(msg.get("role", ""), f"**{msg.get('role', 'unknown')}**")
        when = msg.get("created_at") or ""
        out.append(f"{speaker} · {when}\n\n{msg.get('content', '')}\n")
    return "\n".join(out).rstrip() + "\n"


@chat_app.command("pin")
def chat_pin(chat_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")):
    """Pin a conversation to the top of your list."""
    _emit(api_put_json(f"/api/chat/sessions/{chat_id}/pin", {"pinned": True}), as_json)


@chat_app.command("unpin")
def chat_unpin(chat_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")):
    """Unpin a conversation."""
    _emit(api_put_json(f"/api/chat/sessions/{chat_id}/pin", {"pinned": False}), as_json)


@chat_app.command("rename")
def chat_rename(chat_id: str = typer.Argument(...), title: str = typer.Argument(...),
                as_json: bool = typer.Option(False, "--json")):
    """Rename a conversation."""
    _emit(api_put_json(f"/api/chat/sessions/{chat_id}/title", {"title": title}), as_json)


@chat_app.command("archive")
def chat_archive(chat_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")):
    """Archive a conversation (it leaves your list; nothing is deleted)."""
    _emit(api_put_json(f"/api/chat/sessions/{chat_id}/archived", {"archived": True}), as_json)


@chat_app.command("unarchive")
def chat_unarchive(chat_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")):
    """Restore an archived conversation."""
    _emit(api_put_json(f"/api/chat/sessions/{chat_id}/archived", {"archived": False}), as_json)


@chat_app.command("delete")
def chat_delete(
    chat_id: str = typer.Argument(...),
    permanent: bool = typer.Option(False, "--permanent",
                                   help="Delete for good (archived conversations only) — cannot be undone"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Delete a conversation. Without --permanent this is the web's soft delete."""
    if permanent and not as_json:
        typer.confirm(
            f"Permanently delete conversation {chat_id}? This cannot be undone.",
            abort=True,
        )
    path = f"/api/chat/sessions/{chat_id}/permanent" if permanent else f"/api/chat/sessions/{chat_id}"
    _emit(api_delete(path), as_json)
```

`_emit(body, as_json)` prints `json.dumps(body, indent=2, default=str)` under `--json` and a one-line human summary otherwise; wrap every call in the module's existing `V2ClientError` handling. Add `files` as a sub-Typer (`agnes chat files <id>` listing `GET /api/chat/sessions/{id}/files`, `agnes chat files download <id> <file-id> [--to <path>]` streaming `GET …/files/download`) and `transcript` looping `GET …/messages` until the server reports no more, emitting `render_transcript(...)` in human mode and `{"messages": [...]}` under `--json`. Extend the existing `chat sessions` command with `--archived/--all/--limit/--cursor`, passing them through so the envelope comes back.

- [ ] **Step 8: Run the CLI test**

Run: `.venv/bin/pytest tests/test_cli_chat_sessions.py -v`
Expected: PASS (6 passed)

- [ ] **Step 9: Commit**

```bash
git add app/api/chat.py cli/commands/chat.py src/audit_posture.py tests/test_api_chat_sessions_paging.py tests/test_cli_chat_sessions.py
git commit -m "feat(chat): conversation pin/rename/archive/delete, files, transcript and paged sessions"
```

---

### Task 6: Suggestions migration (spec §5.4), five ordered steps

**Files:**
- Create: `app/chat/suggestions.py`, `tests/test_chat_suggestions_parity.py`, `tests/fixtures/suggestions/js_output.json`
- Modify: `app/api/chat.py` (new route), `app/web/static/js/chat_dashboard.js`, `app/web/templates/chat.html`, `cli/commands/chat.py`, `src/audit_posture.py`
- Test: `tests/test_chat_suggestions.py`, `tests/test_cli_chat_suggestions.py`

**Interfaces:**
- Consumes: `app.auth_context.{AuthContext, build_auth_context}` (Task 1).
- Produces:
  - `app.chat.suggestions.build_suggestions(auth: AuthContext, snapshot: dict) -> dict` → `{"items": [{"id", "label", "icon", "action": {"kind", "text"}, "sources": [...]}]}`.
  - `app.chat.suggestions.ICON_KEYS` — the semantic icon vocabulary (`doc`, `person`, `chart`, `compare`, `calendar`, `chat`, `bars`, `search`, `x`).
  - `GET /api/chat/suggestions`.
  - CLI `agnes chat suggestions [--json]`.

The spec's order is binding: **document → implement → capture-and-compare → switch the page → add the CLI.** Do not reorder.

- [ ] **Step 1 (spec step 1): Document the current derivation, in the new module's docstring**

Read `app/web/static/js/chat_dashboard.js:88-320` and record, as prose in `app/chat/suggestions.py`'s module docstring: the four task sets (`TASKS`, `ADMIN_ZERO_TASKS`, `MEMBER_ZERO_TASKS`, `ADMIN_TASKS`), the two inputs that pick between them (`_capabilities.tables_total`, `_capabilities.is_admin`), the tri-state rule (`total === 0` → zero-tasks split by admin; else admin → `ADMIN_TASKS`; else `TASKS`), the null-capabilities fallthrough ("null means unknown, never empty — it falls through to the normal set"), the ordering (source array order, `priority = 10 + index`) and the absence of a cap. Note explicitly that the JS is **not** stack-filtered today, so the spec's "filtered to the caller's stack" is satisfied by `tables_total` being the caller's RBAC-scoped count (`app/web/router.py:13377-13389`) — no extra filter is introduced in this task.

- [ ] **Step 2 (spec step 2): Write the failing port test**

```python
# tests/test_chat_suggestions.py
"""build_suggestions — the Python port of chat_dashboard.js's selection."""

from app.auth_context import AuthContext, CREDENTIAL_SESSION
from app.chat.suggestions import ICON_KEYS, build_suggestions


def _auth(is_admin=False):
    return AuthContext(user={"id": "u1"}, account_id="u1", email="a@example.com",
                       credential=CREDENTIAL_SESSION, is_admin=is_admin, admin_elevated=is_admin,
                       features={})


def test_member_with_data_gets_the_four_member_starters():
    items = build_suggestions(_auth(), {"tables_total": 7, "is_admin": False})["items"]
    assert [i["id"] for i in items] == ["summarize", "find-owner", "explain-metric", "compare-revenue"]


def test_admin_with_data_gets_the_admin_starters():
    items = build_suggestions(_auth(True), {"tables_total": 7, "is_admin": True})["items"]
    assert [i["id"] for i in items] == [
        "admin-who-sees-what", "admin-unreachable", "admin-definitions", "admin-try-as-analyst",
    ]


def test_zero_data_splits_by_what_the_caller_can_act_on():
    member = build_suggestions(_auth(), {"tables_total": 0, "is_admin": False})["items"]
    admin = build_suggestions(_auth(True), {"tables_total": 0, "is_admin": True})["items"]
    assert [i["id"] for i in member] == ["zero-what-is-here", "zero-get-access"]
    assert [i["id"] for i in admin] == ["zero-how-to-connect", "zero-what-possible"]


def test_unknown_capabilities_fall_through_to_the_normal_set():
    items = build_suggestions(_auth(), {})["items"]
    assert [i["id"] for i in items] == ["summarize", "find-owner", "explain-metric", "compare-revenue"]


def test_items_carry_the_wire_shape():
    for item in build_suggestions(_auth(), {"tables_total": 3, "is_admin": False})["items"]:
        assert set(item) == {"id", "label", "icon", "action", "sources"}
        assert item["icon"] in ICON_KEYS
        assert item["action"]["kind"] == "prompt"
        assert item["action"]["text"].strip()
        assert isinstance(item["sources"], list)
```

- [ ] **Step 3: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_chat_suggestions.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.chat.suggestions'`

- [ ] **Step 4: Implement the port**

```python
# app/chat/suggestions.py
"""<the §5.4 step-1 documentation from Step 1 goes here, in full>"""

from __future__ import annotations

from typing import Any

from app.auth_context import AuthContext

#: Semantic icon names. The catalog ships NAMES, not SVG: the web keeps its
#: inline sprites (`ICONS` in chat_dashboard.js) and the desktop draws its
#: own, so shipping markup would make one client's asset the wire format.
ICON_KEYS = ("doc", "person", "chart", "compare", "calendar", "chat", "bars", "search", "x")

_ACTION_PROMPT = "prompt"

#: The four member starters — id, label, icon, opener — copied verbatim from
#: chat_dashboard.js's TASKS so the migration changes the SOURCE of the list,
#: never its content. The capture-and-compare test is what holds that true.
_MEMBER_TASKS: tuple[dict[str, Any], ...] = (
    {"id": "summarize", "label": "Summarize a document", "icon": "doc", "text": "<verbatim opener>"},
    {"id": "find-owner", "label": "Find an owner or expert", "icon": "person", "text": "<verbatim opener>"},
    {"id": "explain-metric", "label": "Explain a metric or term", "icon": "chart", "text": "<verbatim opener>"},
    {"id": "compare-revenue", "label": "Compare revenue trends", "icon": "bars", "text": "<verbatim opener>"},
)
_ADMIN_TASKS: tuple[dict[str, Any], ...] = (...)        # admin-who-sees-what … admin-try-as-analyst
_ADMIN_ZERO_TASKS: tuple[dict[str, Any], ...] = (...)   # zero-how-to-connect, zero-what-possible
_MEMBER_ZERO_TASKS: tuple[dict[str, Any], ...] = (...)  # zero-what-is-here, zero-get-access


def _select(snapshot: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    """Which set is honest for this caller — the JS rule, unchanged.

    `tables_total` absent means UNKNOWN, never empty: an unparseable snapshot
    is not evidence of an empty instance, so it falls through to the normal
    set rather than accusing a working workspace of being empty.
    """
    total = snapshot.get("tables_total")
    is_admin = bool(snapshot.get("is_admin"))
    if total == 0:
        return _ADMIN_ZERO_TASKS if is_admin else _MEMBER_ZERO_TASKS
    return _ADMIN_TASKS if is_admin else _MEMBER_TASKS


def build_suggestions(auth: AuthContext, snapshot: dict[str, Any]) -> dict[str, Any]:
    """The caller's suggested actions (spec §5.4).

    Filtering to the caller's own reach happens HERE, before any caching, and
    the result is never cached across users: `snapshot["tables_total"]` is the
    RBAC-scoped count `_chat_capability_snapshot` computed for THIS caller.
    """
    return {
        "items": [
            {
                "id": task["id"],
                "label": task["label"],
                "icon": task["icon"],
                "action": {"kind": _ACTION_PROMPT, "text": task["text"]},
                "sources": [],
            }
            for task in _select(snapshot)
        ]
    }
```

Copy each opener byte-for-byte from the JS. `<verbatim opener>` placeholders must not survive into the committed file.

Run: `.venv/bin/pytest tests/test_chat_suggestions.py -v` → PASS (5 passed)

- [ ] **Step 5 (spec step 3): Capture the JS output and assert the Python output is identical**

Capture once, by hand, into a checked-in fixture — the JS module is the authority being frozen:

```bash
node -e '
const m = require("./scripts/dev/suggestions_capture.cjs");
console.log(JSON.stringify(m.captureAll(), null, 2));
' > tests/fixtures/suggestions/js_output.json
```

`scripts/dev/suggestions_capture.cjs` is a ~20-line CommonJS shim that imports the four task arrays and the `buildSuggestedActions` selection from `app/web/static/js/chat_dashboard.js` and emits `{"<case>": [{"id","title","description","icon_key","opener"}]}` for the four cases `member_with_data`, `admin_with_data`, `member_zero`, `admin_zero`. Commit both the shim and the fixture — the shim is how a reviewer re-captures after a JS change.

```python
# tests/test_chat_suggestions_parity.py
"""The Python port must equal the JS it replaces, case for case (spec §5.4 step 3).

The fixture is a CAPTURE of chat_dashboard.js's own output (regenerate with
scripts/dev/suggestions_capture.cjs). It is the migration's whole safety
argument: the list may move server-side, it may not change while it moves.
"""

import json
from pathlib import Path

from app.auth_context import AuthContext, CREDENTIAL_SESSION
from app.chat.suggestions import build_suggestions

_FIXTURE = Path(__file__).parent / "fixtures" / "suggestions" / "js_output.json"

_CASES = {
    "member_with_data": ({"tables_total": 7, "is_admin": False}, False),
    "admin_with_data": ({"tables_total": 7, "is_admin": True}, True),
    "member_zero": ({"tables_total": 0, "is_admin": False}, False),
    "admin_zero": ({"tables_total": 0, "is_admin": True}, True),
}


def _auth(is_admin):
    return AuthContext(user={"id": "u1"}, account_id="u1", email="a@example.com",
                       credential=CREDENTIAL_SESSION, is_admin=is_admin, admin_elevated=is_admin, features={})


def test_python_output_matches_the_captured_js_output():
    captured = json.loads(_FIXTURE.read_text())
    for case, (snapshot, is_admin) in _CASES.items():
        js = captured[case]
        py = build_suggestions(_auth(is_admin), snapshot)["items"]
        assert [i["id"] for i in py] == [j["id"] for j in js], case
        assert [i["label"] for i in py] == [j["title"] for j in js], case
        assert [i["icon"] for i in py] == [j["icon_key"] for j in js], case
        assert [i["action"]["text"] for i in py] == [j["opener"] for j in js], case
```

Run: `.venv/bin/pytest tests/test_chat_suggestions_parity.py -v`
Expected: PASS — if it fails, the port is wrong; fix the Python, never the fixture.

- [ ] **Step 6 (spec step 4): Add the endpoint and switch the page to it**

```python
# app/api/chat.py — appended
@router.get("/suggestions")
async def get_suggestions(
    request: Request,
    user: dict = Depends(require_chat_access),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The caller's "Suggested for you" list (spec §5.4).

    Never cached across users: the snapshot it selects on is the caller's own
    RBAC-scoped table count.
    """
    _reject_restricted_principal(user, "read suggested actions")
    from app.auth_context import build_auth_context
    from app.chat.suggestions import build_suggestions
    from app.web.router import _chat_capability_snapshot

    auth = build_auth_context(user, request=request, conn=conn)
    return build_suggestions(auth, _chat_capability_snapshot(conn, user))
```

Declare `"GET /api/chat/suggestions": "exempt:ui_support"` in `READ_POSTURE` — it backs the chat empty state and returns no content beyond the caller's own starter prompts.

Then in `app/web/static/js/chat_dashboard.js`: replace `buildSuggestedActions`'s body with a `fetch("/api/chat/suggestions")`, keep `_renderActionCard` unchanged, map `item.icon` through the existing `ICONS` table, and render the spec's three states — items, the empty state (`"No suggested actions yet"` / `"Ask {brand} anything below, or add more relevant sources and capabilities to your Stack."`), and, on a failed fetch, `"Couldn't load suggestions"` plus a retry, **never** the empty state. Delete the four task arrays and the `TODO(personalization)` block from the JS; the module keeps only rendering.

Run: `.venv/bin/pytest tests/test_chat_page.py tests/test_chat_suggestions.py tests/test_chat_suggestions_parity.py -v`
Expected: PASS (adapt the file name if the chat-page suite is named differently — `ls tests | grep chat_page`).

- [ ] **Step 7 (spec step 5): Add the CLI command**

```python
# cli/commands/chat.py — appended
@chat_app.command("suggestions")
def chat_suggestions(as_json: bool = typer.Option(False, "--json")):
    """What Agnes suggests you ask, for your own stack."""
    try:
        body = api_get_json("/api/chat/suggestions")
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    items = body.get("items", [])
    if not items:
        typer.echo("No suggested actions yet")
        return
    for item in items:
        typer.echo(f"  {item['label']}")
```

```python
# tests/test_cli_chat_suggestions.py
import json

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


def test_suggestions_json_is_the_server_body(monkeypatch):
    body = {"items": [{"id": "summarize", "label": "Summarize a document", "icon": "doc",
                       "action": {"kind": "prompt", "text": "…"}, "sources": []}]}
    monkeypatch.setattr("cli.commands.chat.api_get_json", lambda path, **p: body)
    result = runner.invoke(app, ["chat", "suggestions", "--json"])
    assert json.loads(result.stdout) == body


def test_empty_and_failed_are_distinguishable(monkeypatch):
    from cli.v2_client import V2ClientError

    monkeypatch.setattr("cli.commands.chat.api_get_json", lambda path, **p: {"items": []})
    ok = runner.invoke(app, ["chat", "suggestions"])
    assert ok.exit_code == 0 and "No suggested actions yet" in ok.stdout

    def _raise(path, **p):
        raise V2ClientError(status_code=503, body={"detail": "chat_disabled"})

    monkeypatch.setattr("cli.commands.chat.api_get_json", _raise)
    failed = runner.invoke(app, ["chat", "suggestions"])
    assert failed.exit_code == 1, "a failed fetch must not read as an empty result (spec §5.4)"
```

Run: `.venv/bin/pytest tests/test_cli_chat_suggestions.py -v`
Expected: PASS (2 passed)

- [ ] **Step 8: Commit**

```bash
git add app/chat/suggestions.py app/api/chat.py app/web/static/js/chat_dashboard.js app/web/templates/chat.html cli/commands/chat.py scripts/dev/suggestions_capture.cjs src/audit_posture.py tests/test_chat_suggestions.py tests/test_chat_suggestions_parity.py tests/test_cli_chat_suggestions.py tests/fixtures/suggestions/js_output.json
git commit -m "feat(chat): serve suggested actions from the server under a capture-and-compare migration"
```

---

### Task 7: `GET /api/me`, `agnes whoami --json`, `agnes status --json` fields

**Files:**
- Modify: `app/api/me.py`, `app/instance_config.py` (instance id accessor if absent), `cli/commands/auth.py`, `cli/commands/status.py`, `cli/main.py`, `src/audit_posture.py`
- Test: `tests/test_api_me.py`, `tests/test_cli_whoami.py`

**Interfaces:**
- Consumes: `app.auth_context.build_auth_context` (Task 1), `app.instance_config.get_instance_id` (Task 2).
- Produces:
  - `GET /api/me` → the §5.5 body exactly.
  - `agnes whoami [--json]` as a **top-level alias of the existing `agnes auth whoami` callback** (one implementation, two names — the pattern `cli/main.py` already uses for `self-upgrade` / `self-update`).
  - `agnes status --json` gains `api_url`, `account_id`, `instance_id`.

- [ ] **Step 1: Write the failing endpoint test**

```python
# tests/test_api_me.py
"""GET /api/me — who the caller is, what this instance offers (spec §5.5)."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(seeded_app)


def test_body_is_the_spec_shape(client, seeded_tokens):
    body = client.get("/api/me", headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).json()
    assert set(body) == {"account_id", "name", "first_name", "email", "is_admin", "admin_elevated",
                         "credential", "features", "brand", "instance", "journey"}
    assert set(body["features"]) == {"can_chat", "can_agent_profiles", "can_news", "password_auth", "data_apps"}
    assert set(body["brand"]) == {"name"}
    assert set(body["instance"]) == {"id", "web_url"}
    assert set(body["journey"]) == {"started", "completed_steps", "total_steps"}


def test_first_name_is_the_leading_word_of_the_display_name(client, seeded_tokens):
    body = client.get("/api/me", headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).json()
    if body["name"]:
        assert body["first_name"] == body["name"].split()[0]


def test_web_url_is_the_configured_public_url_not_the_request_host(client, seeded_tokens, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    body = client.get("/api/me", headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).json()
    assert body["instance"]["web_url"] == "https://agnes.example.com"


def test_admin_elevation_is_reported_separately_from_admin(client, seeded_tokens):
    body = client.get("/api/me", headers={"Authorization": f"Bearer {seeded_tokens['admin']}"}).json()
    assert body["is_admin"] is True
    assert isinstance(body["admin_elevated"], bool)
```

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_api_me.py -v`
Expected: FAIL with `assert 404 == 200`-shaped errors (`/api/me` has no `GET` handler; only `/api/me/onboarded` and siblings exist).

- [ ] **Step 3: Implement the endpoint**

```python
# app/api/me.py — appended to the existing router (prefix "/api/me")
#: How many onboarding steps the journey has. Named because `/api/me` and the
#: rail's progress ring must show the same denominator.
_JOURNEY_STEPS = ("stack_setup_done", "explored_stack", "catalog_discovered",
                  "use_anywhere", "agent_created", "onboarded")


@router.get("")
async def get_me(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Who the caller is and what this instance offers them (spec §5.5).

    Composes the session principal, the feature flags the rail template
    already evaluates, and the journey — so a client never has to scrape the
    rail to learn whether Agents or News exist for this account.
    """
    from app.auth_context import build_auth_context
    from app.instance_config import get_instance_brand, get_instance_id, get_public_url
    from src.repositories import user_journey_repo

    auth = build_auth_context(user, request=request)
    name = str(user.get("name") or "")
    try:
        journey = user_journey_repo().get(auth.account_id)
    except Exception:  # noqa: BLE001 - identity must answer even when the journey read fails
        journey = {}
    completed = sum(1 for key in _JOURNEY_STEPS if journey.get(key))
    return {
        "account_id": auth.account_id,
        "name": name,
        "first_name": name.split()[0] if name.split() else "",
        "email": auth.email,
        "is_admin": auth.is_admin,
        "admin_elevated": auth.admin_elevated,
        "credential": auth.credential,
        "features": auth.features,
        "brand": {"name": get_instance_brand()},
        "instance": {"id": get_instance_id(), "web_url": get_public_url()},
        "journey": {
            "started": bool(journey.get("first_asked")) or completed > 0,
            "completed_steps": completed,
            "total_steps": len(_JOURNEY_STEPS),
        },
    }
```

Declare `"GET /api/me": "exempt:self"` in `READ_POSTURE` (the caller reading their own account).

Run: `.venv/bin/pytest tests/test_api_me.py -v` → PASS (4 passed)

- [ ] **Step 4: Write the failing CLI test**

```python
# tests/test_cli_whoami.py
"""agnes whoami / agnes status — the desktop's bootstrap reads (spec §5.5)."""

import json

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()

_ME = {"account_id": "u_1", "name": "Alex Doe", "first_name": "Alex", "email": "alex@example.com",
       "is_admin": False, "admin_elevated": False, "credential": "stack_pat",
       "features": {"can_chat": True, "can_agent_profiles": True, "can_news": False,
                    "password_auth": False, "data_apps": True},
       "brand": {"name": "Agnes"},
       "instance": {"id": "i_1", "web_url": "https://agnes.example.com"},
       "journey": {"started": True, "completed_steps": 5, "total_steps": 6}}


def test_whoami_json_is_the_server_body(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._fetch_me", lambda: _ME)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == _ME


def test_auth_whoami_is_the_same_command(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._fetch_me", lambda: _ME)
    assert json.loads(runner.invoke(app, ["auth", "whoami", "--json"]).stdout) == _ME


def test_status_json_carries_the_cache_key_fields(monkeypatch):
    monkeypatch.setattr("cli.commands.status._identity_for_status",
                        lambda: {"api_url": "https://agnes.example.com", "account_id": "u_1", "instance_id": "i_1"})
    body = json.loads(runner.invoke(app, ["status", "--json"]).stdout)
    assert body["api_url"] == "https://agnes.example.com"
    assert body["account_id"] == "u_1"
    assert body["instance_id"] == "i_1"
```

- [ ] **Step 5: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_cli_whoami.py -v`
Expected: FAIL — `AttributeError: <module 'cli.commands.auth'> has no attribute '_fetch_me'`, and `agnes whoami` exits 2 (`No such command 'whoami'`).

- [ ] **Step 6: Implement the CLI changes**

In `cli/commands/auth.py`: add `_fetch_me()` calling `api_get_json("/api/me")` and returning the body (raising the typed errors of Task 9 when unauthenticated). Rewrite `whoami`'s `--json` branch to emit that body verbatim, and its human branch to print name, email, instance web URL and the token status line. Keep `_whoami_sandbox()` untouched.

In `cli/main.py`, register the alias next to the other groups:

```python
# `agnes whoami` is the SAME callback as `agnes auth whoami` — one
# implementation, two names, exactly like self-upgrade / self-update above.
from cli.commands.auth import whoami as _whoami

app.command("whoami")(_whoami)
```

In `cli/commands/status.py`: add `_identity_for_status()` returning `{"api_url": get_server_url(), "account_id": ..., "instance_id": ...}` from a best-effort `GET /api/me` (empty strings when offline — the desktop keys its cache on these, and a *wrong* value would mix workspaces, so a failed read returns `""`, never a guess), and merge it into the `info` dict before the `--json` emit.

Run: `.venv/bin/pytest tests/test_cli_whoami.py -v` → PASS (3 passed)

- [ ] **Step 7: Commit**

```bash
git add app/api/me.py app/instance_config.py cli/commands/auth.py cli/commands/status.py cli/main.py src/audit_posture.py tests/test_api_me.py tests/test_cli_whoami.py
git commit -m "feat(me): GET /api/me plus whoami and status identity fields"
```

---

### Task 8: `agnes agent list --json` card fields from `app/agents_model.py`

**Files:**
- Create: `app/agents_model.py`
- Modify: `app/api/agents_admin.py` (`_serialize`, `list_agents`), `app/web/templates/agents.html`, `cli/commands/agent.py`
- Test: `tests/test_agents_model.py`, `tests/test_api_agents_card.py`

**Interfaces:**
- Consumes: `app.auth_context.{AuthContext, build_auth_context}` (Task 1).
- Produces:
  - `app.agents_model.build_agent_card(row: dict, auth: AuthContext) -> dict` → `{"status", "role", "counts": {"knowledge", "tools", "surfaces"}, "slug", "ownership": {"kind", "owner_name"}, "management": {"edit": {...}, "delete": {...}}}`.
  - `/api/v1/agents` rows gain a `card` key (additive; every existing field stays).
  - `agnes agent list --json` passes the enriched rows through unchanged.

- [ ] **Step 1: Write the failing model test**

```python
# tests/test_agents_model.py
"""build_agent_card — one projection behind the web cards and `agent list`."""

from app.agents_model import build_agent_card
from app.auth_context import (
    CREDENTIAL_SESSION,
    CREDENTIAL_STACK_PAT,
    AuthContext,
)


def _auth(credential=CREDENTIAL_SESSION, uid="u1"):
    return AuthContext(user={"id": uid}, account_id=uid, email="a@example.com",
                       credential=credential, is_admin=False, admin_elevated=False, features={})


_ROW = {"id": "a1", "slug": "sales", "name": "Sales", "status": "ready", "role": "Answers revenue questions",
        "knowledge": [{"id": "crm"}], "plugins": [{"id": "p1"}, {"id": "p2"}],
        "surfaces": {"web": True}, "mine": True, "is_default": False, "owner_user_id": "u1"}


def test_counts_come_from_the_hydrated_axes():
    card = build_agent_card(_ROW, _auth())
    assert card["counts"] == {"knowledge": 1, "tools": 2, "surfaces": 1}


def test_status_and_role_ride_the_row():
    card = build_agent_card(_ROW, _auth())
    assert card["status"] == "ready"
    assert card["role"] == "Answers revenue questions"


def test_a_row_without_a_slug_says_so_explicitly():
    card = build_agent_card({**_ROW, "slug": None}, _auth())
    assert card["slug"] is None


def test_ownership_kinds():
    assert build_agent_card(_ROW, _auth())["ownership"]["kind"] == "mine"
    assert build_agent_card({**_ROW, "is_default": True}, _auth())["ownership"]["kind"] == "default"
    shared = build_agent_card({**_ROW, "mine": False, "owner_name": "Dana"}, _auth())
    assert shared["ownership"] == {"kind": "shared", "owner_name": "Dana"}


def test_a_pat_caller_is_told_management_lives_in_the_browser():
    card = build_agent_card(_ROW, _auth(CREDENTIAL_STACK_PAT))
    for action in ("edit", "delete"):
        assert card["management"][action]["available"] is False
        assert card["management"][action]["location"] == "browser"
        assert card["management"][action]["reason"] == "interactive_session_required"
        assert card["management"][action]["path"] == "/agents?open=a1"


def test_a_session_caller_may_manage_their_own_agent():
    card = build_agent_card(_ROW, _auth())
    assert card["management"]["edit"]["available"] is True
    assert card["management"]["delete"]["available"] is True


def test_the_default_agent_is_never_deletable():
    card = build_agent_card({**_ROW, "is_default": True}, _auth())
    assert card["management"]["delete"]["available"] is False
    assert card["management"]["delete"]["reason"] == "default_agent_undeletable"
```

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_agents_model.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.agents_model'`

- [ ] **Step 3: Implement `app/agents_model.py`**

```python
"""The Agents card projection — one function behind the web cards and the CLI.

Spec: §5.7. The /agents page derives status, counts and ownership in
JavaScript today (app/web/templates/agents.html::agentCard / agentCounts /
ownedByHtml); `agnes agent list` derives nothing and the desktop would have
to derive all of it. One server projection is what stops three answers to
"is this agent ready".
"""

from __future__ import annotations

from typing import Any

from app.auth_context import CREDENTIAL_SESSION, AuthContext

#: Why a control is unavailable. `interactive_session_required` is the
#: server's own policy (every mutating /api/v1/agents route takes
#: `require_session_token`, which 403s any PAT); `default_agent_undeletable`
#: is the 400 `DELETE /api/v1/agents/{id}` answers for the seeded agent.
REASON_INTERACTIVE_SESSION_REQUIRED = "interactive_session_required"
REASON_NOT_OWNER = "not_owner"
REASON_DEFAULT_AGENT_UNDELETABLE = "default_agent_undeletable"

#: Where the builder for one agent lives on the web.
def builder_path(agent_id: str) -> str:
    return f"/agents?open={agent_id}"


def _counts(row: dict[str, Any]) -> dict[str, int]:
    surfaces = row.get("surfaces") or {}
    return {
        "knowledge": len(row.get("knowledge") or []),
        "tools": len(row.get("plugins") or []),
        "surfaces": len([k for k, v in surfaces.items() if v]) if isinstance(surfaces, dict) else len(surfaces),
    }


def _ownership(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("is_default"):
        return {"kind": "default", "owner_name": None}
    if row.get("mine") is False:
        return {"kind": "shared", "owner_name": row.get("owner_name")}
    return {"kind": "mine", "owner_name": None}


def _control(*, allowed: bool, reason: str | None, agent_id: str, interactive: bool) -> dict[str, Any]:
    if allowed and interactive:
        return {"available": True, "location": "native", "reason": None, "path": builder_path(agent_id)}
    return {
        "available": False,
        "location": "browser",
        "reason": reason or (None if interactive else REASON_INTERACTIVE_SESSION_REQUIRED),
        "path": builder_path(agent_id),
    }


def build_agent_card(row: dict[str, Any], auth: AuthContext) -> dict[str, Any]:
    """The card fields for one agent row, for THIS caller's credential."""
    interactive = auth.credential == CREDENTIAL_SESSION
    agent_id = str(row.get("id") or "")
    owns = row.get("mine") is not False
    return {
        "status": "ready" if (row.get("status") or "") == "ready" else "draft",
        "role": row.get("role") or "",
        "counts": _counts(row),
        "slug": row.get("slug") or None,
        "ownership": _ownership(row),
        "management": {
            "edit": _control(allowed=owns, reason=None if owns else REASON_NOT_OWNER,
                             agent_id=agent_id, interactive=interactive),
            "delete": _control(
                allowed=owns and not row.get("is_default"),
                reason=(REASON_DEFAULT_AGENT_UNDELETABLE if row.get("is_default")
                        else (None if owns else REASON_NOT_OWNER)),
                agent_id=agent_id,
                interactive=interactive,
            ),
        },
    }
```

Note `_control`'s ordering: a reason the server would refuse regardless of credential (default agent, not the owner) wins over `interactive_session_required`, so the card never tells a PAT caller "open the browser" for something the browser would refuse too.

Run: `.venv/bin/pytest tests/test_agents_model.py -v` → PASS (7 passed)

- [ ] **Step 4: Write the failing endpoint test, then wire the endpoint**

```python
# tests/test_api_agents_card.py
"""/api/v1/agents gains `card` additively (spec §5.7)."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(seeded_app)


def test_existing_fields_survive_and_card_is_added(client, seeded_tokens, seeded_agent):
    rows = client.get("/api/v1/agents", headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).json()["data"]
    row = next(r for r in rows if r["id"] == seeded_agent["id"])
    for legacy in ("id", "slug", "name", "model", "token_budget_monthly", "is_default", "mine"):
        assert legacy in row, "the snapshot change is additive (spec §5.7)"
    assert set(row["card"]) == {"status", "role", "counts", "slug", "ownership", "management"}
```

In `app/api/agents_admin.py::_serialize`, after the existing body and only when `uid is not None`, attach `out["card"] = build_agent_card(out, auth)` — thread an `auth: AuthContext | None` parameter through `_serialize` and build it once in `list_agents` / `get_agent` (never per row).

Run: `.venv/bin/pytest tests/test_api_agents_card.py tests/test_agents_page_governance.py -v` → PASS

- [ ] **Step 5: Switch the web cards to the server fields**

In `app/web/templates/agents.html`: `agentCounts(a)` returns `a.card.counts.knowledge + ' knowledge · ' + …` (keeping the existing wording and the `plannedSurfaces` suffix), `statusPill` reads `a.card.status`, `ownedByHtml` reads `a.card.ownership.owner_name`, and the Ready/Drafts split filters on `a.card.status`. Delete no other behaviour.

Run: `.venv/bin/pytest tests/test_agents_page_governance.py tests/test_agents_page_policy_disclosure.py -v` → PASS

- [ ] **Step 6: Commit**

```bash
git add app/agents_model.py app/api/agents_admin.py app/web/templates/agents.html cli/commands/agent.py tests/test_agents_model.py tests/test_api_agents_card.py
git commit -m "feat(agents): shared card projection behind the Agents page and agent list --json"
```

---

### Task 9: `agnes auth status` and the shared typed auth errors

**Files:**
- Create: `cli/auth_errors.py`
- Modify: `cli/commands/auth.py`, `cli/v2_client.py` (raise the typed errors), `cli/commands/library.py`, `cli/commands/chat.py`
- Test: `tests/test_cli_auth_status.py`

**Interfaces:**
- Consumes: `_fetch_me` (Task 7).
- Produces:
  - `cli.auth_errors.NotSignedIn` / `cli.auth_errors.CredentialExpired` — exceptions carrying `code` (`"not_signed_in"` / `"credential_expired"`) and a remedy line.
  - `cli.auth_errors.emit(exc, *, as_json: bool) -> None` — one renderer; under `--json` it prints `{"error": <code>, "message": ...}` and exits 1.
  - `agnes auth status [--json]` → `{"signed_in", "credential", "account_id", "instance_id", "expires_at"}`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cli_auth_status.py
"""agnes auth status|login|logout and the shared typed errors (spec §5.8)."""

import json

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


def test_status_json_shape_when_signed_in(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._auth_status_payload", lambda: {
        "signed_in": True, "credential": "stack_pat", "account_id": "u_1",
        "instance_id": "i_1", "expires_at": "2026-12-01T00:00:00+00:00"})
    body = json.loads(runner.invoke(app, ["auth", "status", "--json"]).stdout)
    assert set(body) == {"signed_in", "credential", "account_id", "instance_id", "expires_at"}
    assert body["signed_in"] is True


def test_status_json_when_signed_out_is_not_an_error(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._auth_status_payload", lambda: {
        "signed_in": False, "credential": None, "account_id": None, "instance_id": None, "expires_at": None})
    result = runner.invoke(app, ["auth", "status", "--json"])
    assert result.exit_code == 0, "`status` reports the signed-out state; it does not fail on it"
    assert json.loads(result.stdout)["signed_in"] is False


def test_a_missing_credential_is_the_typed_not_signed_in_error(monkeypatch):
    from cli.auth_errors import NotSignedIn

    def _raise():
        raise NotSignedIn()

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    result = runner.invoke(app, ["whoami", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"] == "not_signed_in"


def test_an_expired_credential_is_its_own_code(monkeypatch):
    from cli.auth_errors import CredentialExpired

    def _raise():
        raise CredentialExpired()

    monkeypatch.setattr("cli.commands.auth._fetch_me", _raise)
    result = runner.invoke(app, ["whoami", "--json"])
    assert json.loads(result.stdout)["error"] == "credential_expired"


def test_logout_reports_whether_the_server_token_was_revoked(monkeypatch):
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda: False)
    body = json.loads(runner.invoke(app, ["auth", "logout", "--json"]).stdout)
    assert body["signed_out"] is True
    assert body["server_token_revoked"] is False
```

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_cli_auth_status.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'cli.auth_errors'` and `No such command 'status'` under `agnes auth`.

- [ ] **Step 3: Implement the shared errors**

```python
# cli/auth_errors.py
"""The two credential failures every Agnes command reports the same way.

Spec §5.8: one code per state so a client (the desktop) can map both to the
single "Sign in to Agnes" screen instead of guessing from prose that differs
per command.
"""

from __future__ import annotations

import json as _json

import typer

CODE_NOT_SIGNED_IN = "not_signed_in"
CODE_CREDENTIAL_EXPIRED = "credential_expired"


class AuthError(Exception):
    code = ""
    message = ""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)
        if message:
            self.message = message


class NotSignedIn(AuthError):
    code = CODE_NOT_SIGNED_IN
    message = "Not signed in. Run: agnes auth login"


class CredentialExpired(AuthError):
    code = CODE_CREDENTIAL_EXPIRED
    message = "Your credential expired. Run: agnes auth login"


def emit(exc: AuthError, *, as_json: bool) -> None:
    """Render one auth failure and exit 1 — the only renderer, so the wording
    and the code cannot drift between commands."""
    if as_json:
        typer.echo(_json.dumps({"error": exc.code, "message": exc.message}, indent=2))
    else:
        typer.echo(exc.message, err=True)
    raise typer.Exit(1)
```

Raise them where credentials are resolved: in `cli/v2_client.py::_raise_for_status`, translate a `401` whose body names an expired token into `CredentialExpired` and any other `401` into `NotSignedIn`; in `cli/commands/auth.py::_fetch_me`, raise `NotSignedIn` when `get_token()` is empty. Catch `AuthError` in `cli/commands/{auth,library,chat}.py` command bodies and call `emit(exc, as_json=as_json)`.

- [ ] **Step 4: Implement `agnes auth status` and `--json` on `logout`**

```python
# cli/commands/auth.py — appended
@auth_app.command("status")
def auth_status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Whether this machine is signed in, as which account, until when."""
    payload = _auth_status_payload()
    if as_json:
        typer.echo(json.dumps(payload, indent=2, default=str))
        return
    if not payload["signed_in"]:
        typer.echo("Signed in: no   (run: agnes auth login)")
        return
    typer.echo(f"Signed in : yes ({payload['credential']})")
    typer.echo(f"Account   : {payload['account_id']}")
    typer.echo(f"Instance  : {payload['instance_id']}")
    typer.echo(f"Expires   : {payload['expires_at'] or 'never'}")
```

`_auth_status_payload()` reads the local token (`get_token()`, `cli.token_status` for the expiry) and, when one is present, `_fetch_me()` for `account_id` / `instance_id` / `credential`; a server that cannot be reached yields `signed_in: True` with `account_id: None` rather than a guess. `logout` grows `--json` emitting `{"signed_out": true, "server_token_revoked": <bool>}` from a `_revoke_server_token()` helper, and keeps the copy about scope in the human branch.

Run: `.venv/bin/pytest tests/test_cli_auth_status.py -v` → PASS (5 passed)

- [ ] **Step 5: Commit**

```bash
git add cli/auth_errors.py cli/commands/auth.py cli/v2_client.py cli/commands/library.py cli/commands/chat.py tests/test_cli_auth_status.py
git commit -m "feat(auth): agnes auth status and the shared typed credential errors"
```

---

### Task 10: `agnes search` result routing (spec §5.9)

The command already exists (`cli/commands/search.py`, `GET /api/knowledge/search`, already a `_COHORT` row with `knowledge_search`). What is missing is the `open` field that tells a client whether a result opens natively or in the browser.

**Files:**
- Modify: `app/api/knowledge.py` (the search response builder), `cli/commands/search.py`
- Test: `tests/test_api_knowledge_search_open.py`, `tests/test_cli_search_open.py`

**Interfaces:**
- Consumes: `app.library_model.LIBRARY_DISPATCH` (Task 1) for the kinds the desktop can open natively.
- Produces: every result in `GET /api/knowledge/search` carries `open`, either `{"native": {"destination": "library", "key": "<kind>:<id>"}}` or `{"path": "/library/..."}`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_api_knowledge_search_open.py
"""Search results say how to open them (spec §5.9)."""

import pytest
from fastapi.testclient import TestClient

from app.library_model import LIBRARY_DISPATCH


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(seeded_app)


def test_every_result_carries_exactly_one_open_route(client, seeded_tokens):
    body = client.get("/api/knowledge/search", params={"q": "a", "k": 20},
                      headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).json()
    results = body["results"] if isinstance(body, dict) else body
    assert results, "the seed should return at least one hit for a broad query"
    for hit in results:
        assert "open" in hit
        assert ("native" in hit["open"]) != ("path" in hit["open"]), "exactly one of native/path"


def test_a_library_kind_opens_natively_with_its_row_key(client, seeded_tokens):
    body = client.get("/api/knowledge/search", params={"q": "a", "k": 20},
                      headers={"Authorization": f"Bearer {seeded_tokens['member']}"}).json()
    results = body["results"] if isinstance(body, dict) else body
    native = [h for h in results if "native" in h["open"]]
    for hit in native:
        kind, _, _ = hit["open"]["native"]["key"].partition(":")
        assert kind in LIBRARY_DISPATCH
        assert hit["open"]["native"]["destination"] == "library"
```

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_api_knowledge_search_open.py -v`
Expected: FAIL with `assert 'open' in {...}` — results carry no routing today.

- [ ] **Step 3: Implement**

Find the search response builder (`grep -n "def .*search" app/api/knowledge*.py`) and add, per result, one helper:

```python
#: Result kinds the desktop can open in its own Library destination. Anything
#: else routes to a web path: a file's own page and a collection page are
#: browser state in the surface matrix (spec §3.7), and claiming otherwise
#: would open an empty native screen.
_NATIVE_SEARCH_KINDS = frozenset(LIBRARY_DISPATCH)


def _open_route(result: dict) -> dict:
    kind = result.get("kind") or result.get("type") or ""
    item_id = result.get("id") or ""
    if kind in _NATIVE_SEARCH_KINDS and item_id:
        return {"native": {"destination": "library", "key": f"{kind}:{item_id}"}}
    return {"path": result.get("href") or result.get("path") or "/library"}
```

Map the search engine's own kind vocabulary onto the Library kinds before the lookup (a `dict` constant beside `_NATIVE_SEARCH_KINDS`), never by string-munging at the call site.

In `cli/commands/search.py`, print the origin per hit in the human renderer (`native` → the Library key, `path` → the web path) so the CLI is as legible as the JSON.

Run: `.venv/bin/pytest tests/test_api_knowledge_search_open.py tests/test_cli_search_open.py -v` → PASS

- [ ] **Step 4: Commit**

```bash
git add app/api/knowledge.py cli/commands/search.py tests/test_api_knowledge_search_open.py tests/test_cli_search_open.py
git commit -m "feat(search): results carry native-or-browser open routing"
```

---

### Task 11: `agnes library upload` (spec §5.10)

**Files:**
- Modify: `cli/commands/library.py`
- Test: `tests/test_cli_library_upload.py`

**Interfaces:**
- Consumes: `api_get_json` / the collections upload path used by `cli/commands/collections.py:319-385`, and `GET /api/library/{kind}/{id}` (Task 3).
- Produces: `agnes library upload <path> [--as <name>] [--json]` → the new Library row (the Task 2 wire shape).

No new endpoint: Library upload is `POST /api/collections` + `POST /api/collections/{id}/files`, which is exactly what the web's "+ Add → Upload a file" modal posts to.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cli_library_upload.py
"""agnes library upload — the Library's own upload, not the chat one (spec §5.10)."""

import json

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


def test_upload_creates_a_collection_then_uploads_then_returns_the_row(monkeypatch, tmp_path):
    src = tmp_path / "notes.md"
    src.write_text("hello")
    calls = []

    monkeypatch.setattr("cli.commands.library.api_post_json",
                        lambda path, payload: calls.append((path, payload)) or {"id": "col1"})
    monkeypatch.setattr("cli.commands.library.api_post_multipart",
                        lambda path, files, data=None: calls.append((path, "multipart"))
                        or [{"filename": "notes.md", "file_id": "f1", "processing_status": "pending"}])
    monkeypatch.setattr("cli.commands.library.api_get_json",
                        lambda path, **p: {"row": {"key": "files:col1", "kind": "files", "id": "col1",
                                                   "name": "notes.md", "description": "",
                                                   "backing": {"service": "stack_artefacts", "type": "files"},
                                                   "owner": {"kind": "me", "label": "You", "name": None, "is_me": True},
                                                   "sharing": {"kind": "private", "label": "Private"},
                                                   "access": {"member": True, "requirement": "none",
                                                              "label": "Your agents use this",
                                                              "actions": {"add": {"available": False,
                                                                                  "reason": "already_member",
                                                                                  "label": None},
                                                                          "remove": {"available": True,
                                                                                     "reason": None,
                                                                                     "label": "Remove"}}},
                                                   "detail_path": "/library/col1"}})

    result = runner.invoke(app, ["library", "upload", str(src), "--json"])
    assert result.exit_code == 0, result.stdout
    assert calls[0][0] == "/api/collections"
    assert calls[1][0] == "/api/collections/col1/files"
    assert json.loads(result.stdout)["kind"] == "files"


def test_a_missing_file_fails_before_any_request(monkeypatch, tmp_path):
    def _boom(*a, **k):
        raise AssertionError("no request may be made for a path that does not exist")

    monkeypatch.setattr("cli.commands.library.api_post_json", _boom)
    result = runner.invoke(app, ["library", "upload", str(tmp_path / "nope.md")])
    assert result.exit_code != 0
```

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_cli_library_upload.py -v`
Expected: FAIL — exit code 2, `No such command 'upload'`.

- [ ] **Step 3: Implement**

```python
# cli/commands/library.py — appended
from pathlib import Path

from cli.v2_client import api_post_multipart


@library_app.command("upload")
def library_upload(
    path: Path = typer.Argument(..., exists=True, file_okay=True, dir_okay=False, readable=True,
                                help="Local file to upload into your Library"),
    name: str | None = typer.Option(None, "--as", help="Name for the Library row (default: the file name)"),
    as_json: bool = typer.Option(False, "--json", help="Emit the new Library row as JSON"),
):
    """Upload a file to your Library — yours alone, and your agents can search it.

    This is NOT the chat composer's "Attach a file" (spec §5.10): that puts a
    file into one conversation's workspace. This stores it as your artifact,
    visible in Library → Artifacts.
    """
    title = name or path.name
    try:
        collection = api_post_json("/api/collections", {"title": title})
        api_post_multipart(
            f"/api/collections/{collection['id']}/files",
            files={"files": (path.name, path.read_bytes(), "application/octet-stream")},
        )
        body = api_get_json(f"/api/library/files/{collection['id']}")
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    row = body["row"]
    if as_json:
        typer.echo(json_lib.dumps(row, indent=2, default=str))
        return
    typer.echo(f"Uploaded {path.name} → {row['name']} [{row['kind']}/{row['id']}]")
```

Confirm `POST /api/collections`'s required body fields first (`grep -n "class .*Collection.*Request\|def create_collection" app/api/collections.py`) and send exactly those — no invented defaults.

Run: `.venv/bin/pytest tests/test_cli_library_upload.py -v` → PASS (2 passed)

- [ ] **Step 4: Commit**

```bash
git add cli/commands/library.py tests/test_cli_library_upload.py
git commit -m "feat(library): agnes library upload"
```

---

### Task 12: Shared vocabulary catalog + rendered web check (spec §4, web half)

**Files:**
- Create: `clients/shared/vocabulary.json`, `tests/test_vocabulary_catalog.py`
- Test: as above

**Interfaces:**
- Consumes: nothing.
- Produces: `clients/shared/vocabulary.json` with top-level `{"version": 1, "keys": {...}, "desktop_only": {...}}`; each key entry is `{"text": str, "vars": [str], "web": {"file": str, "selector": str}}`.

- [ ] **Step 1: Write the failing catalog-structure test**

```python
# tests/test_vocabulary_catalog.py
"""The shared chrome-string catalog (spec §4).

Two guards, both about the SAME risk — the desktop and the web saying
different words for one thing:

1. structure — every key declares its text, its interpolation variables and
   the web location that owns it;
2. rendered check — the text really appears in the rendered page at that
   location, with variables substituted. Rendered, not grepped: escaping and
   markup changes must not fail it, and an unused template must not pass it.
"""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

CATALOG = Path(__file__).resolve().parents[1] / "clients" / "shared" / "vocabulary.json"

_VAR_RE = re.compile(r"\{([a-z_]+)\}")


@pytest.fixture(scope="module")
def catalog():
    return json.loads(CATALOG.read_text())


def test_catalog_shape(catalog):
    assert catalog["version"] == 1
    assert catalog["keys"], "an empty catalog would pass every other test vacuously"
    for key, entry in catalog["keys"].items():
        assert re.fullmatch(r"[a-z_]+(\.[a-z_]+)+", key), f"{key} is not a semantic id"
        assert entry["text"].strip()
        assert sorted(entry["vars"]) == sorted(set(_VAR_RE.findall(entry["text"]))), key
        assert entry["web"]["file"] and entry["web"]["selector"], key


def test_desktop_only_entries_each_carry_a_rationale(catalog):
    for key, entry in catalog["desktop_only"].items():
        assert entry["text"].strip(), key
        assert entry["rationale"].strip(), f"{key} must say why it has no web counterpart"


def test_the_registry_is_printed_for_review(catalog, capsys):
    """Printing is the point (spec §4): a reviewer sees every desktop-only
    addition in the test output rather than having to diff the catalog."""
    for key, entry in sorted(catalog["desktop_only"].items()):
        print(f"desktop_only  {key}: {entry['text']!r} — {entry['rationale']}")
    assert capsys.readouterr().out
```

- [ ] **Step 2: Run it and watch it fail**

Run: `.venv/bin/pytest tests/test_vocabulary_catalog.py -v`
Expected: FAIL with `FileNotFoundError: .../clients/shared/vocabulary.json`

- [ ] **Step 3: Write the catalog**

Seed it from the strings the evidence report `ia-web.md` §6 cites, each with its real web location. Shape:

```json
{
  "version": 1,
  "keys": {
    "rail.new_chat": {"text": "New chat", "vars": [], "web": {"file": "app/web/templates/_app_rail.html", "selector": "#new-chat"}},
    "rail.view_all_chats": {"text": "View all chats", "vars": [], "web": {"file": "app/web/templates/_app_rail.html", "selector": "#rail-history a[href='/chats']"}},
    "rail.library": {"text": "Library", "vars": [], "web": {"file": "app/web/templates/_app_rail.html", "selector": "#nav-artefacts"}},
    "rail.agents": {"text": "Agents", "vars": [], "web": {"file": "app/web/templates/_app_rail.html", "selector": "a[href='/agents']"}},
    "rail.take_to_tools": {"text": "Take {brand} to your tools", "vars": ["brand"], "web": {"file": "app/web/templates/_app_rail.html", "selector": "a[href='/how-it-works#connect']"}},
    "rail.chats_empty": {"text": "No conversations yet.", "vars": [], "web": {"file": "app/web/templates/_app_rail.html", "selector": "#chat-list .rail-empty"}},
    "rail.chats_error": {"text": "Couldn't load your conversations", "vars": [], "web": {"file": "app/web/templates/_app_rail.html", "selector": "#chat-list .rail-error"}},
    "chat.ask_anything": {"text": "Ask {brand} anything", "vars": ["brand"], "web": {"file": "app/web/templates/chat.html", "selector": ".rdb h1"}},
    "chat.suggested_for_you": {"text": "Suggested for you", "vars": [], "web": {"file": "app/web/templates/chat.html", "selector": "#rdb-actions h2"}},
    "chat.suggestions_empty": {"text": "No suggested actions yet", "vars": [], "web": {"file": "app/web/templates/chat.html", "selector": "#rdb-actions-empty"}},
    "chat.files": {"text": "Files", "vars": [], "web": {"file": "app/web/templates/chat.html", "selector": "#chat-thread-header .chat-files-btn"}},
    "chat.copy_transcript": {"text": "Copy transcript", "vars": [], "web": {"file": "app/web/templates/chat.html", "selector": "#chat-copy-transcript"}},
    "library.title": {"text": "Library", "vars": [], "web": {"file": "app/web/templates/library.html", "selector": ".idx-head h1"}},
    "library.definitions": {"text": "Definitions", "vars": [], "web": {"file": "app/web/templates/library.html", "selector": ".definitions-strip h2"}},
    "library.browse_definitions": {"text": "Browse definitions →", "vars": [], "web": {"file": "app/web/templates/library.html", "selector": ".definitions-strip a"}},
    "library.search_placeholder": {"text": "Search library…", "vars": [], "web": {"file": "app/web/templates/library.html", "selector": "#lib-search"}},
    "library.tab_knowledge": {"text": "Knowledge", "vars": [], "web": {"file": "app/web/templates/library.html", "selector": "#lib-tabs [data-tab='knowledge']"}},
    "library.tab_capabilities": {"text": "Capabilities", "vars": [], "web": {"file": "app/web/templates/library.html", "selector": "#lib-tabs [data-tab='capabilities']"}},
    "library.empty": {"text": "Your library is empty", "vars": [], "web": {"file": "app/web/templates/library.html", "selector": ".lib-empty h3"}},
    "agents.title": {"text": "Agents", "vars": [], "web": {"file": "app/web/templates/agents.html", "selector": ".idx-head h1"}},
    "agents.band_ready": {"text": "Ready", "vars": [], "web": {"file": "app/web/templates/agents.html", "selector": ".ag-group-h h2"}},
    "agents.empty": {"text": "No agents yet", "vars": [], "web": {"file": "app/web/templates/agents.html", "selector": ".ag-empty h3"}}
  },
  "desktop_only": {
    "desktop.settings": {"text": "Desktop settings…", "vars": [], "rationale": "The web has no per-machine settings screen; the CLI path and developer switch live only on the Mac."},
    "desktop.developer_section": {"text": "Developer", "vars": [], "rationale": "Developer surfaces are hidden behind a desktop-only switch (spec §3.6)."},
    "desktop.show_developer_tools": {"text": "Show developer tools", "vars": [], "rationale": "The switch itself; no web counterpart."},
    "desktop.one_shot_run": {"text": "One-shot run", "vars": [], "rationale": "A CLI-only debugging lane with no web surface."},
    "desktop.opens_in_browser": {"text": "Opens in your browser", "vars": [], "rationale": "Names a jump the web never has to explain to itself (spec §2.6)."},
    "desktop.manage_agent": {"text": "Manage agent", "vars": [], "rationale": "The task label for the browser jump the server's PAT policy forces (spec §3.4)."},
    "desktop.sign_out": {"text": "Sign out", "vars": [], "rationale": "The web says Logout for a browser session; this signs the CLI out on this Mac."},
    "desktop.sign_out_confirm": {"text": "This signs the Agnes CLI out on this Mac, including your terminal. Your token is removed from this machine, not revoked on the server.", "vars": [], "rationale": "Scope copy that is only true of a machine-local credential (spec §3.8)."},
    "desktop.sign_in": {"text": "Sign in…", "vars": [], "rationale": "Counterpart of the above."},
    "desktop.update_cli_for_files": {"text": "Update the Agnes CLI to see generated files", "vars": [], "rationale": "Capability gating on the CLI version has no web equivalent (spec §3.2)."},
    "desktop.copying": {"text": "Copying…", "vars": [], "rationale": "The web copies from memory; the desktop fetches the transcript first (spec §3.2)."},
    "desktop.suggestions_error": {"text": "Couldn't load suggestions", "vars": [], "rationale": "The web renders the empty state on failure; the desktop must distinguish the two (spec §5.4)."}
  }
}
```

Verify every `selector` against the live templates before committing — a selector that matches nothing fails Step 4, which is the point.

- [ ] **Step 4: Add the rendered check and run it**

```python
# tests/test_vocabulary_catalog.py — appended
_PAGES = {
    "app/web/templates/_app_rail.html": "/chat",
    "app/web/templates/chat.html": "/chat",
    "app/web/templates/library.html": "/library",
    "app/web/templates/agents.html": "/agents",
}


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(seeded_app)


def _rendered(client, token, path):
    r = client.get(path, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, f"{path} did not render: {r.status_code}"
    return r.text


def test_every_catalog_key_appears_in_its_rendered_page(client, seeded_tokens, catalog):
    from selectolax.parser import HTMLParser

    from app.instance_config import get_instance_brand

    brand = get_instance_brand()
    pages = {file: HTMLParser(_rendered(client, seeded_tokens["member"], url)) for file, url in _PAGES.items()}
    missing = []
    for key, entry in catalog["keys"].items():
        tree = pages[entry["web"]["file"]]
        node = tree.css_first(entry["web"]["selector"])
        if node is None:
            missing.append(f"{key}: selector {entry['web']['selector']!r} matched nothing")
            continue
        expected = entry["text"].replace("{brand}", brand)
        haystack = (node.text(deep=True) or "") + " " + " ".join(node.attributes.values() if node.attributes else [])
        if expected not in haystack:
            missing.append(f"{key}: {expected!r} not rendered at {entry['web']['selector']!r}")
    assert not missing, "vocabulary drift:\n" + "\n".join(missing)
```

Use whichever HTML parser the repo already depends on (`grep -n "selectolax\|beautifulsoup\|lxml" pyproject.toml`); do not add a dependency for this test — if none is present, parse with `html.parser` and match on the element the selector's id/class names.

Run: `.venv/bin/pytest tests/test_vocabulary_catalog.py -v`
Expected: PASS (4 passed). A failure names the key and the selector — fix the catalog, not the assertion.

- [ ] **Step 5: Commit**

```bash
git add clients/shared/vocabulary.json tests/test_vocabulary_catalog.py
git commit -m "feat(vocabulary): shared chrome-string catalog with a rendered web check"
```

---

### Task 13: Docs, OpenAPI snapshot, triple-surface rows, MCP tools, changelog

**Files:**
- Create: `docs/cli-library.md`, `changelog.d/desktop-web-ia-parity-server-cli.md`
- Modify: `docs/api-reference.md`, `app/api/mcp/foundation_tools.py`, `tests/test_documentation_api_triple_surface.py`, `tests/snapshots/openapi.json`, `CLAUDE.md` (Library paragraph)
- Test: `tests/test_documentation_api_triple_surface.py`, `tests/test_openapi_snapshot.py`, `tests/test_mcp_tool_parity.py`, `tests/test_changelog_integrity.py`

**Interfaces:**
- Consumes: every endpoint and command from Tasks 2–11.
- Produces: `library_list`, `library_show`, `library_add`, `library_remove` MCP tools in `FOUNDATION_TOOL_NAMES`; classified triple-surface rows for every new path; a fresh OpenAPI snapshot; the changelog fragment.

- [ ] **Step 1: Run the classification gate and watch it fail**

Run: `.venv/bin/pytest tests/test_documentation_api_triple_surface.py::test_new_endpoints_are_classified -v`
Expected: FAIL — "6 new endpoint(s) not classified", listing `/api/library`, `/api/library/{kind}/{item_id}`, `/api/library/{kind}/{item_id}/membership`, `/api/me`, `/api/chat/suggestions`.

- [ ] **Step 2: Add the four MCP tools**

```python
# app/api/mcp/foundation_tools.py — inside register_foundation_tools, beside stack_browse
    @tool(read_only=True)
    async def library_list(tab: str = "", query: str = "", limit: int = 50) -> dict:
        """Everything you can draw on, grouped as the Library groups it.

        The unified view across governed data, documents, memory, recipes,
        apps, skills, plugins and agent templates — `stack_browse` and
        `marketplace_search` are the per-service halves of this one list.

        Args:
            tab:   ``knowledge`` or ``capabilities``; empty for both.
            query: Substring to match against names and descriptions.
            limit: Rows per page.

        Returns the `GET /api/library` body: tabs → sections → rows, each row
        carrying `access.actions` telling you whether `library_add` would work.
        """
        params: dict = {"limit": limit}
        if tab:
            params["tab"] = tab
        if query:
            params["query"] = query
        async with httpx.AsyncClient() as c:
            r = await c.get(f"{base_url}/api/library", headers=headers_fn(), params=params, timeout=30)
            _raise_for_status_with_detail(r)
            return r.json()
```

`library_show(kind, item_id)`, `library_add(kind, item_id)` (`read_only=False, idempotent=True`) and `library_remove(kind, item_id)` follow the same pattern against their paths. Add all four names to `FOUNDATION_TOOL_NAMES`.

- [ ] **Step 3: Classify every new path**

```python
# tests/test_documentation_api_triple_surface.py — _COHORT
    # The unified Library (desktop/web IA parity, spec §5.1–§5.2). The three
    # read/write paths join their `stack_browse` / `marketplace_*` siblings on
    # all three surfaces: an agent asking "what can I draw on" should not have
    # to know which of four registries a row came from.
    "/api/library": ("library list", "library_list"),
    "/api/library/{kind}/{item_id}": ("library show", "library_show"),
    "/api/library/{kind}/{item_id}/membership": ("library add", "library_add"),
```

```python
# tests/test_documentation_api_triple_surface.py — _EXEMPT
    "/api/me": (
        "the caller's own identity, feature flags and onboarding progress — "
        "chrome a client bootstraps with, not content. It HAS a CLI (`agnes "
        "whoami`); the exemption is from the MCP surface specifically: an "
        "agent has no use for its owner's admin-elevation state or rail "
        "gating, and handing it one is a disclosure with no task behind it"
    ),
    "/api/chat/suggestions": (
        "the chat empty state's starter prompts, selected for the caller's "
        "own reach. CLI: `agnes chat suggestions`. No MCP tool: these are "
        "prompts a PERSON is offered to click — an agent reading its own "
        "suggested questions is a loop, not a capability"
    ),
```

- [ ] **Step 4: Run the triple-surface and MCP tests**

Run: `.venv/bin/pytest tests/test_documentation_api_triple_surface.py tests/test_mcp_tool_parity.py -v`
Expected: PASS

- [ ] **Step 5: Refresh the OpenAPI snapshot**

Run:
```bash
make update-openapi-snapshot
.venv/bin/pytest tests/test_openapi_snapshot.py -v
```
Expected: PASS, and `git diff --stat tests/snapshots/openapi.json` shows only additions (no removed paths or methods — the listing-shape change in Task 5 is additive query parameters on an existing path).

- [ ] **Step 6: Write the docs**

`docs/cli-library.md` — a user reference covering `agnes library list|show|add|remove|upload`, the kinds and their dispatch, the `access.actions.*.reason` vocabulary with what each one means, the paging flags, and a "related commands" section pointing at `agnes stack`, `agnes marketplace`, `agnes my-stack`, `agnes catalog` (and their help text pointing back). Add the conversation commands (`agnes chat pin|unpin|rename|archive|unarchive|delete|files|transcript|suggestions|sessions`) and the account commands (`agnes whoami`, `agnes auth status|login|logout`) as their own sections. Use `example.com` placeholders only.

`docs/api-reference.md` — add the new endpoints to the `## 9. Endpoint inventory` section with their request parameters and the normative response bodies of spec §5.1, §5.4 and §5.5.

`CLAUDE.md` — one sentence in the Library/Marketplace area naming `app/library_model.py` as the shared derivation and `agnes library` as the façade.

- [ ] **Step 7: Write the changelog fragment**

```markdown
<!-- changelog.d/desktop-web-ia-parity-server-cli.md -->
### Added
- **`agnes library` — one view of everything your agents can draw on.** `list`,
  `show`, `add`, `remove` and `upload` over the new `GET /api/library`, which
  serves the same rows the web Library page renders for the same caller, with a
  structured access model (`member`, `requirement`, `actions` with reasons) and
  server-provided labels. The specialist commands (`agnes stack`,
  `agnes marketplace`, `agnes my-stack`, `agnes catalog`) are unchanged and
  cross-link the new façade. Reference: `docs/cli-library.md`.
- **Conversation management from the CLI.** `agnes chat pin|unpin|rename|archive|
  unarchive|delete [--permanent]`, `agnes chat files` (with `files download`),
  `agnes chat transcript` (the whole thread, never capped) and
  `agnes chat suggestions`. `agnes chat sessions` gains `--archived`, `--all`,
  `--limit` and `--cursor`, and every row now carries `pinned` and `archived`.
- **`GET /api/me` and `agnes whoami`.** Account, credential kind, instance
  feature flags, brand and onboarding progress in one read; `agnes status --json`
  gains `api_url`, `account_id` and `instance_id`.
- **`agnes auth status`**, plus the shared typed credential errors
  `not_signed_in` and `credential_expired` across every command.

### Changed
- **"Suggested for you" is computed on the server.** `GET /api/chat/suggestions`
  serves the list the chat empty state renders; the page keeps only the
  rendering. The selection is unchanged — a capture-and-compare test pins the
  Python output to the JavaScript it replaces.
- **Agents cards come from one projection.** `/api/v1/agents` rows carry an
  additive `card` block (status, role, counts, ownership, management with the
  reason a control is unavailable); the Agents page and `agnes agent list --json`
  both read it instead of deriving their own.
- **Search results say how to open them** — `open.native` for a Library row,
  `open.path` for a web page.

### Internal
- The Library page model moved to `app/library_model.py::build_library_model`,
  which takes an explicit `AuthContext` (credential kind, principal, feature
  flags); the page route and the API are both callers, and a parity test asserts
  they show the same rows for the same user.
- `clients/shared/vocabulary.json` holds the chrome strings the web and the
  desktop share, checked against the rendered pages.
```

- [ ] **Step 8: Run the doc/changelog guards and the lanes**

```bash
.venv/bin/pytest tests/test_changelog_integrity.py -v
.venv/bin/python scripts/verify_syncmap.py
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q
```
Expected: all green. Fix anything your diff broke before committing.

- [ ] **Step 9: Commit**

```bash
git add docs/cli-library.md docs/api-reference.md CLAUDE.md app/api/mcp/foundation_tools.py tests/test_documentation_api_triple_surface.py tests/snapshots/openapi.json changelog.d/desktop-web-ia-parity-server-cli.md
git commit -m "docs(library): CLI and API reference, MCP tools, triple-surface rows, changelog"
```

---

## Self-Review

### 1. Spec coverage

| Spec item | Task |
|---|---|
| §2.3 authorization as explicit input (`AuthContext`) | 1 |
| §5.1 `build_library_model` extraction + page/API parity test | 1 |
| §5.1 `GET /api/library` normative body, paging, counts, `--tab/--section/--query/--filter/--sort/--in-stack` | 2 |
| §5.1 structured `owner` / `sharing` / `access`, closed reason vocabulary | 1 (model) + 2 (wire) |
| §5.1 dispatch table | 1 (table) + 4 (dispatch) |
| §5.1 `library show` with the kind's detail fields (incl. plugin detail parity) | 3 |
| §5.2 `library add|remove`, authoritative row, `unsupported_action`, `not_found` + hint | 4 |
| §5.3 sessions `pinned`/`archived`, `--archived/--all/--limit/--cursor`, web ordering | 5 |
| §5.3 pin/unpin/rename/archive/unarchive/delete[--permanent] | 5 |
| §5.3 `files`, `files download`, `transcript` (uncapped, web layout) | 5 |
| §5.4 five ordered migration steps + capture-and-compare | 6 |
| §5.4 empty vs failed distinguishable | 6 (CLI test + JS states) |
| §5.5 `GET /api/me`, `agnes whoami --json`, `agnes status --json` fields | 7 |
| §5.6 brand and links (`instance.web_url` + path from the data) | 7 (`instance.web_url`), 3/8 (`detail_path`, builder path) |
| §5.7 agent card fields from `app/agents_model.py`, additive snapshot | 8 |
| §5.8 `agnes auth status|login|logout`, shared typed errors | 9 |
| §5.9 `agnes search` + `open` routing | 10 |
| §5.10 `agnes library upload`, distinct from the chat upload | 11 |
| §4 catalog + rendered web check + `desktop_only` registry printed for review | 12 |
| §3.7 server half (endpoints the matrix names as native) | 2–11 |
| §7 server + CLI testing (unit, parity, weaker-credential subset, goldens) | 1–12 |
| §7/§8 OpenAPI snapshot, triple-surface, audit posture, changelog | 4 (audit), 13 (rest) |

**Gaps — deliberate, with reasons:**

- **§5.9 `agnes search` already exists** (`cli/commands/search.py`, already a `_COHORT` row). Task 10 therefore adds only the missing `open` routing rather than a new command. Adjusted per the brief's "adjust boundaries if the code says otherwise".
- **§5.5 `agnes whoami` already exists as `agnes auth whoami`.** Task 7 adds the top-level alias to the same callback rather than a second implementation.
- **§5.10 needs no new endpoint** — the web's "+ Add → Upload a file" posts to `POST /api/collections` + `POST /api/collections/{id}/files`, so Task 11 is CLI-only.
- **§3.4 "the desktop never performs an agent mutation itself in v1"** is a desktop-side rule (step 2); step 1's obligation is only to *report* it, which `card.management` does (Task 8).
- **§3.9 synchronization rules** are desktop-side (step 2). Step 1 supplies the two inputs they need — `account_id` and `instance_id` on `/api/me` and `agnes status --json` (Task 7).
- **§6 desktop changes** and the Swift half of §4 (`Vocabulary.swift` generation, the build-time literal test) are step 2 by the spec's own rollout (§8) and are out of scope here; Task 12 ships the catalog they will generate from.
- **§7 release gates** are manual, side-by-side-with-the-web checks that need the desktop build; they belong to step 2.
- **§3.7 `deferred` rows** (`/` skills menu, extra Library facets, start-over onboarding) are explicit non-goals (§9) and get no task by design.

### 2. Placeholder scan

Checked for `TBD`, `TODO`, "implement later", "add appropriate error handling", "similar to Task N", and code steps without code. Findings and fixes, applied inline above:

- Task 6's task arrays carry `"<verbatim opener>"` markers. This is deliberate and bounded: the openers are ~60-line verbatim copies from `chat_dashboard.js:96-260`, and re-typing them into the plan would invite a paraphrase — the step names the exact source lines and Step 5's capture-and-compare test fails if a single character differs. The step text now says explicitly that the markers must not survive into the committed file.
- Task 3's `_DETAIL_BUILDERS` and Task 4's `_dispatch_membership` name functions the implementer must confirm rather than invent; both steps carry the exact `grep` that resolves them and the rule "never duplicate a detail query" / "never over HTTP, never by shelling out".
- Tasks 1, 7, 11 and 12 each carry one "verify this accessor/fixture/dependency exists first" note with the resolving command, rather than asserting a name I did not read.

No other placeholders remain.

### 3. Type consistency

- `AuthContext` fields (`user`, `account_id`, `email`, `credential`, `is_admin`, `admin_elevated`, `features`) are constructed identically in Tasks 1, 6, 7 and 8's tests.
- Credential values are the constants `session` / `user_pat` / `stack_pat` / `agent_pat` everywhere, including `generated_for.credential` (Task 2) and `/api/me.credential` (Task 7).
- `build_library_model(auth, query, conn)` keeps that argument order in Tasks 1, 2, 3 and 4.
- `LibraryQuery` field names (`tab`, `section`, `query`, `filters`, `sort`, `in_stack`, `limit`, `cursor`) match the query-parameter names in Task 2's endpoint and the CLI flags in Tasks 2–4, with the one documented alias pair (`q`/`query`, `filter_`/`filter`).
- The row key set is fixed once in Task 2 (`_ROW_FIELDS`) and asserted with `==`, not `>=`, in Tasks 2, 3 and 11, so a later task cannot quietly widen the wire row.
- `access.actions.*.reason` uses only the six spec constants; Task 8's agent-side reasons are a *different*, separately named vocabulary (`interactive_session_required`, `not_owner`, `default_agent_undeletable`) — the one shared string, `interactive_session_required`, has the same meaning in both.
- `encode_cursor`/`decode_cursor` have one definition (`app/cursor.py`, Task 2) and are used by both Library (Task 2) and conversations (Task 5); both surfaces answer the same typed `invalid_cursor` 400.
- `build_agent_card(row, auth)` is called with that signature in Task 8's model tests and in `_serialize`.
- `build_suggestions(auth, snapshot)` is called with that signature in Task 6's unit test, parity test and endpoint.
- `render_transcript(messages)` is defined and imported under one name (Task 5).
