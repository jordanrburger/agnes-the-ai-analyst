# MCP redesign: handover (2026-10-06)

For whoever continues this. Written by Evgeniia Kuzina's Claude Code session on the day she handed the work over. Read the first two sections, then jump to what you are doing.

## Start here

**Your job has two parts, in this order.**

1. **Review the admin half with fresh eyes.** It is built in draft PR [#2881](https://github.com/keboola/agnes-the-ai-analyst/pull/2881) ([#2828](https://github.com/keboola/agnes-the-ai-analyst/issues/2828)) and has been through an independent UX pass and an independent regression pass, but Evgeniia is **not sure it is finished**. Use it as an admin and as a skeptic: connect a no-credentials server, try a wrong token, close the panel at every step, look at the list at a narrow width and in the empty state. Write down what feels unfinished, confusing or wrong in a comment on #2881. Fix small things on the branch; for anything bigger, say what you would change and why, and do not start it without agreeing it with Evgeniia. Section 5 lists what is already known and deliberately left, so you do not re-report it.
2. **Build the person-facing half, My connections** ([#3481](https://github.com/keboola/agnes-the-ai-analyst/issues/3481)), on top of it. You can work without Evgeniia: the decisions that look like they need her have a default below. Use it, and write "chose the default for X" in the PR description. Ask her only when a default would be wrong or cannot be applied.

**First hour** (for part 1; part 2 starts from step 5)

1. Read sections 1, 3 and 7 of this file, then `changelog.d/2828-mcp-sources-catalog.md` (what users see).
2. Run the app (section 2) and click through `/admin/mcp-sources` and `/me/connections` yourself, with one per-user token source and one per-user OAuth source registered (a dev admin sees every per-user source on My connections).
3. Read `web/src/features/mcp-sources/useConnectFlow.ts` and `CatalogPanel.tsx`; they are the patterns slice 2 reuses.
4. Look at CI on #2881: `gh pr checks 2881`. The 10-05 runs were cancelled by a runner outage; the runs after the 10-06 push are the real ones. If a check is red for a real reason in this PR's own files, fix it on the branch.
5. Read `tests/test_me_connections_oauth_ui.py` (the behaviour spec for the current page) before changing anything about it.

**Defaults for the open decisions** (the reasoning is in section 7.5):

- Keep "connection" for people and "MCP source" for admins; add that to `GLOSSARY.md` in the same PR as the first label change.
- My connections gets a read-only "Shared with you" section only after the Library Connections spec decides where the full list lives; until then do not build it. Slice 1 and 2 cover per-user connections only.
- Show a member a connection's tools by name with writes flagged.
- OAuth returns to My connections with a result step, not a banner.
- Status words come from one server-side field. Reuse the admin vocabulary (Connected, Needs auth, Needs setup, Error, Disabled) and add "Sign-in expired" for a stored token that no longer works; do not invent a third set.
- Use branch `<your-prefix>/my-connections-react` for slice 1, from `feat/mcp-sources-catalog` (or from main once #2881 has landed). Open each slice as a **draft** PR.

**Definition of done for each slice:** `pnpm --dir web check` green, the impacted backend lane green, parity/structure/a11y gates green for the page, a changelog fragment in `changelog.d/`, user docs updated if a label or flow changed (`app/user_docs/`), and the page clicked through in a real browser with a token source, an OAuth source, an expired one and a revoked-access one.

**What needs a human, not you:** marking #2881 ready (Evgeniia wants to read it first), arming auto-merge (main is production), and any change to the end-user vocabulary beyond the default above. Ask for review from a human once Devin's findings on a ready PR are fixed.

**Access:** you need write access to the repo to push to `feat/mcp-sources-catalog`. If you do not have it, branch from it and open your own PR against `main` with `Depends on #2881` in the description.

## 1. Where things stand

| | |
|---|---|
| Issue | [#2828](https://github.com/keboola/agnes-the-ai-analyst/issues/2828) Redesign MCP sources admin page |
| Draft PR | [#2881](https://github.com/keboola/agnes-the-ai-analyst/pull/2881), branch `feat/mcp-sources-catalog` (do not rename it: renaming a PR head branch closes the PR) |
| Admin side | **Built and tested, not signed off.** Catalog, connect flow, list, Detail page, `server.public_url`. Evgeniia is unsure it is finished; the first task is a fresh review (see Start here). |
| My connections (`/me/connections`) | **Not started.** Tracked in [#3481](https://github.com/keboola/agnes-the-ai-analyst/issues/3481); scope and recommendation in section 7. |
| PR state | Draft. Keep it draft until a human decides it is ready: main is production, and ready means "lands as-is once green". |
| CI | The 2026-10-05 runs on this PR were **cancelled after exactly 15 minutes with no step started** (runners never picked the jobs up). Other branches ran fine on 10-06. The first push after this handover starts fresh runs; judge CI from those, not from the old ones. |
| Main | Merged into the branch on 2026-10-06. Only `GLOSSARY.md` conflicted (both new sections kept). |

![The connect panel](2026-10-06-mcp-redesign-handoff/connect-panel.jpg)

## 2. Get it running (10 minutes)

```bash
git fetch origin
git worktree add .worktrees/mcp-redesign origin/feat/mcp-sources-catalog   # or scripts/dev/worktree-spawn.sh
cd .worktrees/mcp-redesign
git switch -c <your-prefix>/mcp-my-connections    # for new work; push to the PR branch only if you are finishing #2881 itself
corepack pnpm --dir web install --frozen-lockfile
corepack pnpm --dir web build                     # the SPA bundle the server serves
```

Then either of these. The second gives you a clean, empty instance with every page switch on:

```bash
# A: your own dev server (use your own DATA_DIR, never the main checkout's)
LOCAL_DEV_MODE=1 DEBUG=0 DATA_DIR=$(mktemp -d) .venv/bin/uvicorn app.main:app --port 9092

# B: the gate server (fresh state, all switches on)
AGNES_GATES_PORT=8881 bash web/gates/serve.sh start   # ...and `stop` when done
```

- `LOCAL_DEV_MODE=1` signs you in as an admin. **Always pass `DEBUG=0`**: `LOCAL_DEV_MODE` implies `DEBUG=1`, which turns on a profiler that makes `/library` take minutes.
- The worktree's `data/` is a symlink to the main checkout's. A second server on the same DuckDB file dies on the lock. Use a scratch `DATA_DIR`.
- A dev instance has no `server.public_url`, so **every OAuth server fails at "Set up sign-in"** with "no public URL is configured". That is the product working. To exercise OAuth end to end, set `public_url` under Server in `/admin/server-config` to an https URL (the OAuth hop to a vendor then needs a vendor app, so most checks stop at the registered step).
- Real servers worth trying with no credentials: **AWS Knowledge** (connects and returns 5 tools). A wrong token against **Stripe** exercises the retry path (401). Delete what you create afterwards.
- Web changes need `corepack pnpm --dir web build` again; the Python server serves the built files.

**Demo connections for My connections.** The page is empty on a fresh instance. Open any page of your dev server in the browser (signed in as the dev admin), paste this into the console, then open `/me/connections`. It registers three per-user sources: a token one, an OAuth one, and a token one that already has a stored token (so it shows Connected). Nothing here calls the vendors.

```js
const call = async (method, path, body) => {
  const r = await fetch(path, { method, credentials: 'include', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  return { status: r.status, json: await r.json().catch(() => null) }
}
const make = (name, url, auth_method) =>
  call('POST', '/api/admin/mcp-sources', { name, transport: 'http', url, enabled: true, scope: 'per_user', auth_method })
await make('demo_github', 'https://api.githubcopilot.com/mcp/', 'bearer')
await make('demo_linear', 'https://mcp.linear.app/mcp', 'oauth')
const stripe = await make('demo_stripe', 'https://mcp.stripe.com', 'bearer')
await call('PUT', `/api/mcp/sources/${stripe.json.id}/my-secret`, { value: 'demo-token' })
```

Remove them with `DELETE /api/admin/mcp-sources/<id>` (ids come from `GET /api/admin/mcp-sources`). To see an expired or revoked-access card you have to stage it: let a stored OAuth token lapse (edit its `expires_at` in `mcp_user_oauth_tokens`), or grant a source to a group, store a token as a member of that group, then revoke the grant.

## 3. What PR #2881 contains

Roughly 100 files, in two stages.

**Stage one (backend, earlier commits).**
- `GET /api/admin/mcp-catalog` and the data file `src/mcp_catalog_data.json` (74 entries, loaded by `src/mcp_catalog.py`; vendored logos in `app/web/static/icons/mcp/`).
- Real `tool_count` per source (it was always 0), `possible_duplicate`, `catalog_slug`, `catalog_icon_name` on the source summary.
- `GET /api/admin/mcp-tools/{tool_id}/grants` (the per-tool grants page always read "0 of N" because this route did not exist).
- `server.public_url` editable in `/admin/server-config` (`app/api/admin.py::_validate_server_section`).
- OAuth connect can return to the admin Detail page (`origin` carried in the signed state, admin sessions only: `app/api/mcp_oauth_connect.py`, `app/auth/oauth_connect_state.py`).
- The Detail page got a UX pass (`app/web/templates/admin_mcp_source_detail.html`; status strip, grouped cards, vendor logo). It is still Jinja.

**Stage two (this week, React).** All in `web/src/features/mcp-sources/`:

| File | What it is |
|---|---|
| `CatalogPanel.tsx` | The wide right-hand panel; picks the view for each step, owns the footer buttons, holds the last view while the panel animates closed. |
| `useConnectFlow.ts` | The whole connect state machine (phases, busy guard, abandon rules, stale-result guard). Start here. |
| `CatalogBrowse.tsx` | Search, category, sort, cards; reads the list so a connected card shows the source's real status. |
| `ConnectSteps.tsx` | Token form, tool choice, groups, result step, OAuth done and manual forms. |
| `api.ts` | Typed client plus hand parsing for the endpoints that return `unknown` (see "Not done"). |
| `status.ts`, `McpIcon.tsx`, `columns.tsx`, `duplicates.ts` | List rows: derived status, logo or monogram, duplicate flag. |
| `web/src/routes/admin/mcp-sources.tsx` | Route: `?add=1`, opens and closes the panel, history handling. |
| `web/src/patterns/SidePanel.tsx` | Gained `size="wide"` (its own commit; split it into its own PR if a reviewer asks). |
| `web/src/api/errors.ts` | `ApiError` now keeps the structured `detail`. |

Other touches: Jinja twin `app/web/templates/admin_mcp_sources.html` (label, empty state), shared `admin_mcp_sources.css` (endpoint truncation), `web/gates/pages.json` (masks with a written reason), `GLOSSARY.md`, `app/user_docs/admin-guide.md`, the `agnes-web-guide` skill references (two copies), `changelog.d/2828-mcp-sources-catalog.md`.

Backend additions in the last pass: `has_icon` on catalog entries, `redirect_uri` in the OAuth discovery failure body, `docs_url` must be https, one duplicate `tool_count` key removed from `_serialize_source`.

## 4. Decisions already made (and why)

Product:
- **Label is "+ Connect an MCP server", not "Connect a source".** "Connect a source" already names the data-source wizard (Library, setup chain, `/admin/data-sources`).
- **A wide side panel, not the large centered modal first agreed.** The design system's `Modal` cannot portal into the SPA root, and a legacy dialog opened over a Radix sheet is inert.
- **Nothing auto-connects and nothing is auto-granted.** The admin picks tools and groups. Read-only tools start on, anything not marked read-only counts as a write and starts off. The source-wide grant is read-only by design; the result step says how many write tools stay admin-only.
- **Existing duplicate rows are flagged, never merged or deleted.** A person decides.
- **OAuth stops after registering the client**, because a token belongs to a person. "Connect your account" is offered, never forced.
- **Closing is guarded.** Dismissal is ignored while a request runs. If the source exists but cannot work yet (bad token, OAuth client missing, manual form open), Escape/X/outside click ask before deleting it; "Remove and close" deletes explicitly. Any other close keeps the source and says what is left to do.

Technical:
- URL matching, not a stored `catalog_slug`: the DuckDB app-state ladder is frozen (A3), so a new column would exist only on Postgres.
- No design-system `Avatar` (it fetches Gravatar from a third-party host) and no `CopyField` (needs a `TooltipProvider` the SPA does not mount).
- Status is derived on the client (`status.ts`) with the same rule as `app/web/static/js/mcp_status.js` on the Detail page. The duplication ends when the Detail page moves to React.
- The Jinja twin of the list deliberately does not get the panel, logos, statuses or duplicate flag; it is the frozen reference.

## 5. Not done, and known edges

- **Untyped responses.** `create`, `introspect`, `grants`, `oauth/register` return `unknown`; `api.ts` parses them by hand, so a renamed backend field silently becomes `0` or `[]`. Fix: `response_model`s on those endpoints (existing endpoints, so a separate change).
- **Manual-OAuth detection is by phrase.** The "enter client details" form appears when the backend message contains `oauth/client`; the "Open Server config" link when it contains `server.public_url`. A discriminator field would be sturdier.
- **Orphan rows.** If an admin closes the tab or navigates away on the OAuth failure screen, nothing can run: the half-made source stays and shows as "Needs auth". A backend sweep or an "incomplete" status would fix it. (There is one such row, `asana`, in the shared dev instance on Evgeniia's machine.)
- **Catalog `verified_note` is returned by the API and never shown.** The notes hold real caveats (Stripe keys needing the "Agent" tag after 2026-10-31, GitHub needing a Copilot seat, Slack needing a workspace-admin-authorised app) but are research text. They need an admin-facing rewrite by a person first.
- **Status granularity.** "Needs setup" covers never-tested and last-test-failed because Agnes does not persist a test result.
- Contrast: auth badge and panel subtitles use the design system's grey (about 3.7:1 measured by a reviewer; axe passes).
- 28 of 74 catalog servers have no vendor SVG and show initials. Adding SVGs makes `has_icon` flip by itself.
- Global files from stage one (`mcp_status.js`, `mcp_icon.js`, `mcp_status.css`, `mcp_icon.css`) exist only for the Jinja Detail page, against the "add no new global file" guidance. They go when the Detail page is flipped.
- The Detail page, the guided builder (`/admin/mcp-sources/new`) and `/admin/mcp-tools/{id}/grants` are still Jinja.

## 6. Traps that cost time

- Run **eslint** after any refactor, not only `tsc` and vitest. A `useCallback` change left eight `exhaustive-deps` errors that only `pnpm lint` (the first step of CI's web job) shows.
- A closed `DialogShell` / `ConfirmAction` is still `role="dialog"` in the DOM. `queryByRole('dialog')` is never null on a page with a delete confirm; always pass `{ name }`.
- `tw:` classes must already exist in the precompiled design-system stylesheet (`web/src/tailwind-classes-exist.test.ts`). Arbitrary values need an inline `style`.
- The structure gate compares **actions by role and name**. A button against a link counts as a difference. Differences by design go in `web/gates/pages.json` as `masks` with a `reason`.
- The gates use an instance with **no MCP sources**, so they only prove the empty state. Rows and the panel are covered by vitest and by hand. A throwaway axe scan of the open panel (Playwright, writes mocked with `page.route`) found no violations; there is no permanent gate for it.
- Playwright `getByLabel('API token')` also matches the show-password button; use `{ exact: true }`.
- A new endpoint trips five registries: the smoke list in `tests/db_pg/test_endpoints_smoke.py` (only the `test-pg` CI shards run it), `docs/api-reference.md`, the REST x CLI x MCP classification in `tests/test_documentation_api_triple_surface.py` (new endpoints must be reachable from the CLI and MCP, or be exempt with a reason; `tests/api_triple_surface_grandfathered.txt` only shrinks), the read/write audit posture in `src/audit_posture.py` (`READ_POSTURE` for a GET), and the OpenAPI snapshot. Regenerate the snapshot and the SPA types together: `TESTING=1 python scripts/generate_openapi.py > tests/snapshots/openapi.json` then `corepack pnpm --dir web gen:api`.
- Shared dev data: other sessions and worktrees on the machine may touch the same dev instance. Never `git add -A` with a `DATA_DIR` inside the repo.
- Never auto-merge without asking Evgeniia (main is production). Never rebase a PR branch; merge main if there is a real conflict.

## 7. My connections (`/me/connections`)

Evgeniia's brief: the same redesign should cover the user-settings side, **My connections**. It is not started. This section is the starting scope, not a design.

*Do not confuse it with the pages that point **other tools at Agnes**: `/me/ai-connector` (aliases `/me/mcp`, `/me/cowork`), `/mcp-connect` ("Connect your editor") and `/how-it-works#connect` ("Take Agnes to your tools"). Those are Agnes as an MCP server for Claude Desktop, Cursor and the like. My connections is the opposite direction: Agnes calling external MCP servers as the signed-in person.*

![My connections today, with demo sources](2026-10-06-mcp-redesign-handoff/my-connections-today.jpg)

### 7.1 What it is today

- Route `me_connections_page` in `app/web/router.py`; template `app/web/templates/me_connections.html` (247 lines, **Jinja**, page-local `connx-*` CSS and an inline script; not in `web/spa-routes.json`).
- Data comes from `app/services/per_user_connections.py::connection_statuses`, which `/agents/schedules`, the agent-schedules API, the Library (`connection_state_by_source`) and the passthrough API also read. One assembly, so the words stay in step. There is **no JSON endpoint for the cards**; the page is server-rendered.
- **Which sources appear:** enabled, `scope='per_user'` MCP sources (purchased-access ones excluded) that the person has a granted tool for, or already holds a credential for, or (admins) all of them. **Shared sources never appear**: a person with only shared connections sees "You have no per-user MCP sources to connect."
- **Per card:** name (the raw identifier, e.g. `demo_github`), one line of how it signs in, a pill (Connected = usable now, Expired = a credential exists but would not pass the server check, Not connected), the admin's `connect_hint`, notes (source has no tools yet; or you lost access and the credential is kept only so you can remove it).
  - OAuth card: `Connect with X` / `Reconnect` (a plain GET into `/api/mcp/sources/{id}/oauth/authorize`), `Test`, `Disconnect`, "Token expires …".
  - Token card: paste field with `Connect` / `Replace token`, `Test`, `Remove`.
  - Controls that would only 403 are not rendered (`can_act` is the one definition of "has authority here"; Disconnect/Remove stay available without a grant).
- Writes go through `PUT|DELETE|POST /api/mcp/sources/{id}/my-secret[/test]` and `DELETE /api/mcp/sources/{id}/oauth/connection` (`app/api/mcp_user_secrets.py`, `app/api/mcp_oauth_connect.py`). After a write the page does `location.reload()`; removal uses the browser's `confirm()`.

### 7.2 Contracts you must keep

Other things link into this page; changing them breaks those places.

| Contract | Used by |
|---|---|
| `/me/connections?source=<id>`: scroll to the card and focus its token field | `app/api/mcp_policy.py` error text shown to people and agents, `app/services/agent_activity.py`, `agents_schedules.html` |
| `?connected=<id>` banner (only if the person really has a token for that id) | OAuth callback, `mcp_oauth_connect.py:392` |
| `?connect_error=<code>` and `?retry=<id>`, fixed message map `CONNECT_ERROR_MESSAGES` (never render caller-supplied text) | OAuth callback and errors |
| Admin-only "Register the OAuth client" link for `client_registration_missing` | same |
| `origin=admin` makes the OAuth callback return to `/admin/mcp-sources/{id}` instead of this page | admin Detail page (this PR) |
| Library row `connection.connect_path`, `state` (`connected` / `expired` / `sign_in_needed`) | `app/library_model.py`, `/connections/{id}` (`connection_detail.html`) |
| User-menu entry "My connections", vocabulary catalog string | `_app_rail.html`, `clients/shared/vocabulary.json`, `tests/test_vocabulary_catalog.py` |
| CLI: `agnes mcp connect`, `disconnect`, `my-secret set|clear|status|test` | `cli/commands/mcp.py` |
| `data-*` hooks the existing tests rely on | `tests/test_me_connections_page.py`, `test_me_connections_oauth_ui.py` (636 lines, the best behaviour spec), `test_web_nav_me_connections.py`, `test_library_connections.py`, `test_mcp_user_secrets.py`, `test_mcp_oauth_connect.py` |

### 7.3 What looks weak next to the new admin experience

(From reading the page and a look at it with demo data; a designer should confirm.)

- Cards show the **raw identifier** (`demo_github`) with no logo, while the admin side now shows vendor logos and display names.
- The pill vocabulary (Connected / Expired / Not connected) differs from the admin list (Connected / Needs auth / Needs setup / Error / Disabled), and an admin and a member can see different words for the same source.
- A source with no tools yet says "No tools are enabled for this source yet", which is an admin concern, on every card, to a member.
- No sense of what connecting gets you (which tools, what the agents will be able to do as you).
- Native `confirm()` dialogs and full-page reloads after every action.
- Token path is a bare paste field; no link to where to generate a token (the catalog has `docs_url` for the catalog servers).
- OAuth connect leaves the app (full redirect) and returns to a banner; there is no in-page progress, and a failure message is a one-liner.
- Shared connections are invisible here, so "which external systems can my agents use?" has no single answer for a member. Spec `2026-09-30-mcp-connections-library-and-builder-chat-design.md` (draft, issue #2824) proposes a Connections section in Library → Capabilities that links to this page for sign-ins; the two should be designed together.
- Not responsive-checked; the page is a 760px column.

### 7.4 Suggested slicing

1. **Flip `/me/connections` to React, no visual change, in its own PR.** Required by `.claude/rules/frontend-mirrors.md`: a feature on a page that is not migrated stays in Jinja, and if it needs the React head you flip first. Needs a typed read endpoint for what `connection_statuses` returns (name it for the person, e.g. `GET /api/me/connections`), the five registries, a `web/spa-routes.json` entry (`chrome: "app"`, `admin: false`; see `/me/issues` and `/me/memory-mining` for existing `/me` route files), a `web/mirrors.json` entry, and parity/structure/a11y gates (they need a gate seed with a per-user source, since the default instance has none).
2. **The redesign on the React page.** Reuse what already exists here: `status.ts` vocabulary, `McpIcon`, the result/step patterns. Move `connection_statuses`' status words into one server-side field so admin list, Detail page, My connections, Library and schedules cannot disagree (this also retires `mcp_status.js`).
3. Optionally the Library "Connections" section from the 2026-09-30 spec.

**Gate seed trap.** The gates run against an instance with no MCP sources, and My connections is empty there. A seed that creates a per-user source (pattern: `web/gates/seed/data-package.ts`, referenced by `"seed": "<name>"` in `web/gates/pages.json`, or run for every page from `web/gates/instance.setup.ts`) leaves a row in instance state, so `/admin/mcp-sources`, which has a React head and a Jinja head, now shows it in **both**. The Jinja twin of the admin list renders old-style rows and the React list new-style ones, so the structure gate on `/admin/mcp-sources` will fail on the rows. Plan for it: either mask the table body on that entry in `pages.json` with a written reason (simplest), or seed from the `/me/connections` entry only and mask the admin list rows. Do not skip the admin page.

### 7.5 Decisions, with the default to use

| Question | Default |
|---|---|
| End-user word: "Connection" or "MCP source"? Today people see "Connection" (Library, My connections, `/connections/{id}`); admins see "MCP sources". `GLOSSARY.md` has both (MCP Source; Connection means a document-system link in Document Intake). | Keep "connection" for people, "MCP source" for admins, and say so in the glossary. Decide before building: it changes every label. |
| Should shared connections appear on My connections? | Yes, as a read-only section ("Shared with you"), so the page answers "what can my agents reach". Needs the Library spec's decision first. |
| Connect in place (panel) or keep the redirect? | OAuth must redirect. Show a result step on return instead of a banner; token servers can use the same in-page steps as the admin panel. |
| Show a member the tools a connection brings? | Yes, names only, read/write flagged. It is what makes "connect" a decision rather than a chore. |

## 8. Verify before you push

```bash
corepack pnpm --dir web check                                   # lint, format, typecheck, vitest, build (~1 min)
python3 scripts/verify_syncmap.py                               # warnings about files from main are noise measured against an old base
source .venv/bin/activate && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q   # ~7 min; one lane per machine
AGNES_GATES_PORT=8881 bash web/gates/serve.sh start && AGNES_GATES_PORT=8881 corepack pnpm --dir web exec playwright test parity structure a11y -g mcp-sources --workers=2
```

`tests/test_startup_instance_yaml_perms.py::test_an_unreadable_overlay_raises_rather_than_falling_back` failed once under load and passes alone; it is unrelated.

Review pipeline once the PR is made ready: Devin reviews ready PRs (not drafts), a clean verdict approves, then the merge queue lands it. Request a human reviewer after Devin's findings are fixed.

## 9. Related reading

- `changelog.d/2828-mcp-sources-catalog.md`: the user-visible description of everything above.
- `docs/superpowers/specs/2026-07-17-per-user-mcp-connect-onboarding-design.md`: why My connections exists.
- `docs/superpowers/specs/2026-07-30-mcp-oauth-sources-design.md`: the OAuth model (per-user tokens, dynamic client registration, PKCE).
- `docs/superpowers/specs/2026-09-30-mcp-connections-library-and-builder-chat-design.md`: Library Connections section (draft).
- `docs/frontend-spa.md`, `.claude/rules/frontend-patterns.md`, `.claude/rules/frontend-mirrors.md`: how a page is flipped and what a feature may use.
- Commit `4f05d8d23` holds the earlier Jinja version of the catalog (an overlay with tabs removed). It is the design spec the React panel was ported from; useful when something looks odd.
