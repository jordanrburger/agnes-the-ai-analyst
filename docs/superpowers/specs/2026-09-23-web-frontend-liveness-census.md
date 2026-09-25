# Web frontend liveness census (2026-09-23)

**Question answered:** how much of the Agnes web UI, of the `/api/` route
table and of the macOS desktop client is *dead* — present in the tree but
unreachable, unreferenced or never rendered — and whether that changes the
migration strategy in
[`2026-09-23-web-frontend-contracts-and-react-design.md`](2026-09-23-web-frontend-contracts-and-react-design.md)
(gradual shell-and-pilot vs. one big-bang rewrite).

**Short answer:** structurally, no. About three quarters of the HTML route
table renders a distinct page in a default-configuration instance; the rest
is redirect shims and feature-gated pages, not abandoned code. Nine static
files out of 269 are unreferenced. Zero API router modules are unwired and
roughly 3 % of API routes have no consumer anywhere in the repository. The
desktop client is a single-drop MVP that is not a chat client. The census
therefore keeps the gradual plan and adds a pruning task plus a guard so dead
surfaces cannot accumulate again. What the census *cannot* see is behavioural
deadness (a page that renders but nobody opens); that needs usage telemetry
from a running instance and is listed as follow-up.

## 1. Method

All numbers come from the repository at commit `7ab7f1c0a` (2026-09-23),
`create_app()` under `TESTING=1`, empty data directory. Scripts live in the
session scratchpad and are reproducible from the descriptions below; none
mutate the tree.

| Pass | What it measures | How |
|---|---|---|
| Route census | size of the surfaces | walk `app.routes`; HTML GET routes = `response_class` subclass of `HTMLResponse`; API routes = path starts with `/api/` |
| Static reachability | templates / JS / CSS nobody references | every `app/web/templates/**/*.html`, `app/web/static/**/*.js|css` must be named (relative path or basename) in some other template, JS or Python file |
| Link reachability | pages no other page links to | `href="…"` literals across templates vs. the HTML route list |
| Feature gating | pages hidden by an instance switch | handler body calls a `get_*_enabled()` / `feature_enabled()` guard and returns a redirect when off |
| Render crawl | pages that actually render | `TestClient` with `get_current_user` / `get_optional_user` / `require_admin` overridden to a fake admin; GET every HTML route, dummy value for path params; lifespan **not** run |
| Inline handlers | UI that points at nothing | `on*="fn(…)"` attributes whose `fn` is not defined in any script |
| Copy scan | stub pages | grep for `coming soon`, `TODO`, `not implemented` in templates |
| API wiring | routers never included | every `APIRouter` in `app/api/**` vs. `include_router` calls |
| API consumers | routes nobody calls | for each `/api/` route, search for its literal path (or a ≥3-segment prefix literal in the same file as every static suffix segment) in `app/web`, `cli/`, `app/api/mcp`, `clients/`, `docs/`, `scripts/`; tests excluded |
| Desktop history | is the client maintained | upstream commit history of `clients/macos/`, CI workflow triggers, docs index, changelog |

Limits, stated up front:

- A route is "consumed" if its path literal appears somewhere; a path built
  by concatenation at runtime is invisible to the search, so the CLI numbers
  are **upper bounds** on deadness (several `agnes admin …` commands compose
  paths from parts).
- A file is "referenced" if its name appears in another source file; a
  template selected by a runtime f-string would look dead. Every hit was
  therefore hand-checked before being called dead.
- The crawl ran with an empty database and without the application lifespan,
  so entity pages 404 and pages needing lifespan state 500. Those statuses
  are classified, not counted as defects.
- Behavioural use (does anyone open this page?) is not observable from the
  repository at all.

## 2. Web UI

### 2.1 Sizes

| Surface | Count |
|---|---|
| HTML GET routes | 127 |
| Templates | 164 |
| JS files | 66 |
| CSS files | 39 |
| `/api/` routes | 703 |

### 2.2 Static reachability

| Finding | Count | Detail |
|---|---|---|
| Templates never rendered, included or extended | **6 / 164** | all six are `_connect/*.html` tool-tab partials, superseded on 2026-09-08 when one agent registry started driving the tool tabs |
| JS never loaded or imported | **2 / 66** | `filter-state.js` (last touched 2026-05-15), `metric_modal.js` (2026-03-27) |
| CSS never linked | **1 / 39** | `metric_modal.css` |
| Pages with no inbound link | 4 / 127 | `/me/cowork`, `/me/mcp` (both are redirect shims), `/_debug/error-surfaces`, `/_debug/throw/exc` (debug tooling) |
| Inline handlers pointing at undefined functions | 0 / 200 | one false positive (`if`) |
| "Coming soon / TODO" copy | 0 stub pages | 15 hits, all legitimate labels or code comments |

Nine unreferenced files out of 269. That is 3 %, not 50–66 %.

### 2.3 Render crawl (125 routes; the two `/_debug/throw*` routes excluded on purpose)

| Status | Count | Classification |
|---|---|---|
| 200 | 68 | renders a page |
| 3xx | 28 | see breakdown below |
| 404 | 26 | 23 entity pages given a dummy id (expected); 3 parameter-free pages that depend on instance configuration (`/login/email`, `/admin/linked-apps`, `/_debug/error-surfaces`) |
| 422 | 1 | `/cli/auth/start` requires query parameters (expected) |
| 500 | 2 | `/chat`, `/chats` — `app.state.chat_config` is set by the lifespan the crawl did not run; harness artefact, not an application bug |

The 28 redirects:

| Kind | Count | Routes |
|---|---|---|
| Feature gated off in default config → `/` | 10 | `/news`, `/admin/news`, `/me/issues`, `/admin/issues`, `/admin/studio`, `/admin/studio/suggestions`, `/admin/studio/{domain}`, `/admin/contribute-skill`, `/admin/knowledge-digests`, `/admin/store` |
| URL-compatibility alias → canonical page | 17 | `/`→`/dashboard`→`/library`, `/me/ai-connector`, `/me/cowork`, `/me/mcp`, `/me/stats`, `/catalog`, `/stack`, `/catalog/semantics`, `/install`, `/marketplace`, `/admin/groups`, `/admin/grants`, `/admin/initial-workspace`, `/admin/agent-prompt`, `/admin/workspace-prompt`, `/profile/sessions` |
| Auth flow | 1 | `/auth/password/setup`→`/login/password` |

So of 127 HTML routes: ~76 % produce a unique rendered page in a default
instance, ~13 % are alias shims kept for old bookmarks, ~8 % are features an
operator has to switch on, ~3 % are debug or auth plumbing. The alias shims
are *deliberately* kept (renamed pages keep their old URLs working) and cost a
few lines each; deleting them is a product decision, not a cleanup.

### 2.4 What the static census cannot answer

"The UI exists but does nothing" is a claim about *behaviour*: a page that
renders, fetches, and is simply never used, or a control whose backend never
finishes the job. Neither the file tree nor a crawl can measure that. The
instance already records what is needed:

- `usage_turns` / `llm_calls` for chat and agent activity,
- `audit_log` for every audited mutation,
- the reverse proxy's access log for page hits.

A 30-day count of HTML GETs per route from the access log, joined to the
route list above, is the cheapest way to settle the question per page. It is
listed as a follow-up in §5 and is an operator task, not a code task.

## 3. API routes

| Finding | Result |
|---|---|
| `APIRouter` modules under `app/api/` never `include_router`ed | **0** |
| Routes whose only in-repo consumer is a test | 106 / 703 (upper bound — CLI composes many paths at runtime) |
| Routes with **no** non-test consumer anywhere in the repo (strict) | **32 / 703 ≈ 4.5 %** |
| … of which legitimate external receivers (webhooks, git/OTLP brokers, runner callbacks, setup-token exchange) | ≈ 8 |
| … genuinely suspicious (no caller, no receiver role) | **≈ 20–25 ≈ 3 %** |
| Routes marked `deprecated=True` | 3 |
| Routes answering `501` | typed `requires_postgres_backend` errors, by design |

The suspicious set, for a deprecate-or-wire follow-up (each is a candidate,
not a verdict — a CLI command composing the path at runtime would hide it):

- `GET/POST /api/sync/settings`, `GET/POST /api/sync/table-subscriptions` —
  per-user sync configuration, which `CLAUDE.md` says no longer exists
- `POST /api/memory/items/{item_id}/mark-mandatory`
- `POST /api/scripts/{script_id}/run`
- `POST /api/telegram/unlink`
- `GET /api/recipes/{slug}`, `GET /api/data-packages/{slug}`
- `GET /api/memory-domain-suggestions/mine`, `GET /api/studio/suggestions/mine`
- `GET /api/facts/corrections`, `PUT/DELETE /api/facts/corrections/{subject_kind}/{subject_id}`, `GET /api/facts/ingest-runs`
- `GET /api/store/categories`, `GET /api/store/owners`, `GET /api/marketplace/categories`
- `PUT /api/my-stack/curated/{marketplace_id}/{plugin_name}`
- `GET /api/user/setup-tokens`, `DELETE /api/user/setup-tokens/{token_id}`
- `GET /api/admin/reports/marketplace-digest`
- `GET/POST/DELETE /api/admin/upgrade-freeze`

Every module these live in was touched upstream within the last four weeks
(`sync.py` 2026-09-22, `facts.py` 2026-09-09, `store.py` 2026-09-22,
`issues.py` 2026-09-23, `recipes.py` 2026-09-15, `admin_upgrade_freeze.py`
2026-08-29, `admin_reports.py` 2026-09-02, `scripts.py` 2026-08-29). These
are live modules with a few orphaned routes, not abandoned modules.

Five `fetch("/api/…")` literals in the web UI resolve to no route and have no
child routes under that prefix; they should be verified against a running
instance (they may hit mounted sub-applications the route walk does not see):
`/api/mcp/http`, `/api/mcp/sse`, `/api/sharing/store_entity`,
`/api/stack/subscription/data_package`, `/api/stack/subscription/memory_domain`.

The earlier finding stands and is unrelated to deadness: 417 of 703 API
routes declare an empty `{}` 200 schema and 140 declare no JSON body, which
is what blocks typed client generation (Plan A, `scripts/list_untyped_api_routes.py`).

## 4. Desktop client (`clients/macos/`)

| Fact | Evidence |
|---|---|
| What it is | "Agnes for macOS (MVP v2)": SwiftUI, 23 files, ~6.4k lines; a CLI-backed Marketplace browser and Agent-Runs cockpit |
| What it is not | a chat client — it has no chat surface, no accounts UI, no signing, no notarisation, no updater |
| Code history | one code-bearing commit (2026-08-16, #1343) plus two README-only touches (2026-09-14) |
| CI | `.github/workflows/macos-desktop.yml` has 158 runs, last 2026-09-23 — but its `paths:` filter includes `cli/commands/chat.py`, `cli/client.py`, `app/api/agent_sessions.py`, `app/api/marketplace.py` and similar, so the runs are caused by backend and CLI edits, not by desktop work |
| Distribution | none (unsigned, no release artefact) |
| Documentation | not in `docs/README.md`; no `CHANGELOG.md` entry |

Conclusion: the desktop client is a five-week-old single-drop prototype that
nobody ships. It cannot be the source of "better answers than the web" because
it has no chat. Any such comparison refers to a different application that is
not in this repository. For the frontend plan it changes nothing: it consumes
the same `/api/v1` and CLI surfaces the spec already treats as first-class,
and the spec's "native stays native" decision holds.

## 5. Implications for the plan

1. **Big-bang is not justified by deadness.** ~76 % of the HTML route table is
   live UI that has to be ported faithfully ("current users notice nothing").
   A rewrite that ships everything at once would have to re-implement ~95
   distinct pages before any of them is verified — the opposite of the
   parity-gate approach. The shell-and-pilot plan
   ([`2026-09-23-frontend-spa-shell-and-pilot.md`](../plans/2026-09-23-frontend-spa-shell-and-pilot.md))
   stays. What *does* change is pacing: with hundreds of commits a day, each
   later wave can carry many pages, because the gates are what make a wave
   safe, not its size.
2. **Prune first, then guard.** The nine unreferenced files are removed in the
   first task of Plan C, and `tests/test_web_asset_reachability.py` makes an
   unreferenced template/script/stylesheet a CI failure from then on.
3. **Alias shims and gated pages are last.** The 17 alias redirects need no
   port at all (the server keeps answering them); the 10 gated pages are
   ported last and only after telemetry says they are switched on somewhere.
4. **Suspicious API routes are a deprecate-or-wire follow-up**, not an argument
   for rewriting anything. Each needs a look at the CLI and MCP surfaces for a
   runtime-composed path before removal. Same for the five unresolved fetch
   literals.
5. **Behavioural deadness is an operator measurement.** Pull 30 days of HTML
   GET counts per route from the reverse-proxy log of a production instance
   and attach the table to this document; pages with zero hits move to the
   "port last / candidate to retire" bucket.
