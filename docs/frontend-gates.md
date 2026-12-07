# Frontend gates

Every web page is React ([`frontend-spa.md`](frontend-spa.md)). These gates
check every page on every ready pull request, against a plain `uvicorn` in
`LOCAL_DEV_MODE=1` — no Docker, no credentials. A draft pull request runs no
gate; marking it ready for review runs them.

Everything lives in `web/gates/`; the package is `web/` (pnpm, Node 22).

## What runs

| Gate | File | What it proves |
|---|---|---|
| Page manifest | `scripts/list_web_routes.py`, `tests/test_web_pages_manifest.py` | The `gate` records in `web/pages/` cover every parameter-free GET HTML route under `app/web`. A new page is gated the day it lands or the test fails. |
| Accessibility | `web/gates/a11y.spec.ts` | axe-core, tags `wcag2a wcag2aa wcag21a wcag21aa`, on every page. Findings not in `web/gates/a11y-allowlist.json` fail; allowlist entries that no longer fire fail too. |
| Layout | `web/gates/layout.spec.ts` | Every `spa: true` page is free of default-coloured links, nested frames, stacked padding and headings glued to the text under them (see [`frontend-spa.md`](frontend-spa.md) → *Spacing and frames*). |
| Guards | `web/gates/guards.spec.ts` | The gates measure what they claim to: landing checks, seeds and allowlist bookkeeping, on pages served by `page.route`. |
| Client navigation | `web/gates/client-navigation.nav.ts` (`pnpm --dir web gates:nav`) | Moving between pages inside the SPA works without a document reload. |
| Design-system contract | `scripts/post-edit-quality.sh` → `tests/test_design_system_contract.py` | Runs on every template or design-system CSS edit made through the agent tooling. Edits made any other way (a script, `sed`) do not fire the hook — run the test by hand. |

## Which gates CI runs

`frontend-gates.yml` asks `scripts/ci/frontend_gates_scope.py` which gates a
diff can affect; the path maps it reads live in
`scripts/ci/frontend_gates_scope.json`.

The jobs run on GitHub-hosted `ubuntu-latest` runners or, when the repository
variable `AGNES_CI_SELF_HOSTED` is `true`, on the self-hosted ARC scale sets
on GKE that `ci.yml` uses: `decide` on `agnes-ci-4gb-1cpu`, each gate shard on
`agnes-ci-4gb-2cpu` (Chromium, the dev-mode server and two Playwright workers
need the 2 CPUs; a shard peaks at about 3.75 GiB), the `frontend-gates`
aggregate on `agnes-ci-4gb-1cpu`. The
check names are the same on either runner.
On the self-hosted runners Chromium's system libraries come with the runner
image (`keboola/agnes-github-runner`, `image/Dockerfile`), so the job installs
only the browser and never runs `apt-get`: an outage of an apt source (the
image's Ubuntu mirrors, its git, GitHub CLI and Docker repositories) cannot
fail a gate. GitHub-hosted runners still install them with `--with-deps`.

- **Pull request: selective.** A changed file under `web/src/` is followed up
  the import graph to the file routes that load it, and each route to its
  gated pages (a layout route takes its children with it); an island entry is
  followed to the templates that mount it. A template under
  `app/web/templates/` selects the pages whose routes render it (directly or
  through a helper in the same module, and through every template that
  includes or extends it); a file under `app/web/static/` selects the pages of
  the templates and scripts that load it. A `web/pages/<page>.json` record
  selects its own page. A change to `tests/snapshots/openapi.json` selects the
  pages that call an operation whose definition changed, directly or through a
  schema it references; a Python module that declares routes (a router under
  `app/api/`, `app/auth/` or anywhere in `backend_python`) selects the gated
  pages it serves and the pages that call the routes it declares. When a
  backend change reaches pages through an API path, an operation or route that
  no page calls by its literal path, a caller that only an ungated route or
  only tests load, selects nothing. The selected pages run every per-page
  gate (a11y, layout) plus the specs that visit them
  (`spec_pages`) and the synthetic guard tests, on one shard.
- **Everything, whenever the answer is not certain.** A path in `everything`
  (the gate harness, `web/src/patterns/`, the theme, the router shell, the
  Python under `app/web/`, dependencies); any import in `web/src/` that
  resolves to no file, `tsconfig.json` alias or declared package, or a module
  name computed at runtime; a `web/src/` module that no file route or island
  loads (one only tests import included); a deleted module that is not a
  route; a template rendered outside a route this scan can follow, or by a
  name Python computes; a static file a Python string names; a Python file
  that names a page asset or renders a page (a router among them, whose routes
  then need a caller), wires routes or middleware, declares a route on a
  router it does not define or outside a decorator, or does not parse; any
  other gate input that is not backend Python (a non-Python file under `src/`,
  `connectors/` or `app/`); a changed gate input that maps to no gated page;
  or a selection over `max_selected_share` of the pages runs the full
  two-shard suite. A template that includes another by a variable takes part
  in every template change. Before a selective run, `decide` lists the
  selection with `playwright test --list` and falls back to the full suite
  unless every selected page has a per-page test in it.
- **Nothing**, when the diff touches no gate input, or only tests, stories and
  the generated `schema.d.ts`, or only backend Python. Backend Python is a
  `.py` file matching `backend_python` (`src/`, `connectors/`, `app/`) that is
  not on an `everything` path (the Python under `app/web/`, `app/main.py`,
  `app/middleware/`, `app/branding.py`, `app/auth/dependencies.py`), declares
  no route (a router is mapped by its routes instead), and, outside its
  docstrings, names no page asset (a string ending in one of
  `page_asset_suffixes`, carrying a `page_asset_markers` text or a
  `page_asset_prefixes` start, or holding the name of any file under
  `app/web/static/`, images included) and uses no identifier from
  `route_wiring` (`add_api_route`, `include_router`, `mount`, middleware,
  `dependency_overrides`, ...) or `page_rendering` (`TemplateResponse`,
  `StaticFiles`, `HTMLResponse`, ...): services, repositories, connectors,
  auth helpers, models. A model whose change reaches a page changes
  `tests/snapshots/openapi.json` too, which selects the pages calling the
  changed operations. Backend Python selects no page on a pull request; the
  merge queue runs every gate on it, and `frontend-gates` is a required check,
  so a backend change that breaks a page is still stopped before it lands.
- **Merge queue, `main` push, manual dispatch: always the full suite**,
  except a queue entry that touches no gate input.

The `frontend-gates` job is the one check name that answers for the
workflow: it passes when the gates that had to run passed, or when none had
to, so a pull request that selects nothing still reports success.

The gate shards build the bundle and run the browser gates; they do not run
the TypeScript typecheck or the API-types freshness check. Those run once per
commit in the `web-static` job of `ci.yml` (part of the required `test`
check), whenever the diff touches `web/`, an API snapshot or a file outside
`web/` that a web source imports. A manual dispatch of `frontend-gates.yml`
has no `ci.yml` run beside it, so it runs both in shard 1.

In the merge queue the first failed step of a shard ejects the entry: the
shard skips the client-navigation smoke, uploads its report and cancels the
run, so the other shard stops too. A gate that fails gets its one Playwright
retry (`retries` in `web/playwright.config.ts`) inside the step before the
step fails. On a pull request every shard runs to the end.

## Running locally

```bash
source .venv/bin/activate
pnpm --dir web install
pnpm --dir web exec playwright install chromium   # once
web/gates/serve.sh start                            # dev-mode server on :8000
pnpm --dir web gates                                # every gate
pnpm --dir web gates:a11y                           # or one of them
web/gates/serve.sh stop
```

`serve.sh` resolves `uvicorn` from the activated virtualenv first, then
`.venv/` at the repo root, then `PATH` — a git worktree can carry a `.venv`
of its own that is not the one you activated, and CI installs into the
system interpreter with no `.venv` at all. Two sessions on one machine
collide on port 8000; give each its own with `AGNES_GATES_PORT`, and point
the gates at it with the matching `AGNES_GATES_BASE_URL`:

```bash
AGNES_GATES_PORT=8100 web/gates/serve.sh start
AGNES_GATES_BASE_URL=$(AGNES_GATES_PORT=8100 web/gates/serve.sh url) pnpm --dir web gates
```

The gate server's app-state is Postgres, so the Postgres-only pages
(Artifacts, the wallet, decisions, Improvement, the inbox and the rest) are
gated like any other. `start` boots the Postgres bundled with the `dev` extra
(`pixeltable-pgserver`, the one `tests/db_pg` uses) in
`output/pg-<port>`, recreates the database `agnes_gates_<port>` on it, and
`stop` stops it; no Docker and no system Postgres are needed, in CI or
locally. To use a server of your own instead, set `AGNES_GATES_PG_URL` to a
URL of a role that may drop and create that database. The `instance.yaml` it
writes turns on Artifacts (with the `local` object-store backend under the
data directory, so no bucket either) and the Postgres-only feature switches
those pages sit behind.

`start` refuses a port something is already listening on, and its pidfile,
log and data directory all name that port
(`output/uvicorn-<port>.{pid,log}`, `output/data-<port>`; override the last
with `AGNES_GATES_DATA_DIR`). All of it matters for the same reason the
gates exist. Starting anyway would leave uvicorn dead on
the bind while the readiness probe was answered by the **other** server —
someone's own instance, with their data, their switches and their session —
and the gates would axe-audit that and report green about a
server this script never configured. A shared pidfile is the mirror image:
the second session reads the first one's live pid, is told "already
running", and measures a port with nothing on it — and a shared data
directory is worse still, since `start` *deletes* it to get an empty state
and would take the running server's database with it.

Readiness therefore checks that the recorded pid is alive *before* it
believes a healthy answer, and a server that exits during startup fails the
command immediately with the tail of its own log rather than after 90 s of
polling (`AGNES_GATES_READY_TIMEOUT` shortens that wait). The inverse case
is handled at the other end: a server that never becomes healthy is killed
rather than left behind, because a live pid that answers nothing is exactly
what a later `start` would adopt — so that short-circuit now checks health
too, and refuses instead of handing the gates a wedged server.

A live pid and a healthy port are two facts about what may be two
processes, so neither check trusts the other. Before `start` reuses a
running server — and before the readiness loop declares one ready — it asks
`lsof` which pid actually **listens** on the port, and refuses if that is
someone else's: a pidfile left by a crashed run, or our own uvicorn losing
the bind race and dying slowly while another session's server answers every
probe. Where `lsof` is missing the answer is "cannot tell" and the previous
behavior stands, rather than a guess that refuses every legitimate reuse.
Each health probe is bounded (`--connect-timeout 2 --max-time 5`): a
listener that accepts the connection and never answers would otherwise hold
`curl` open with no deadline, and since every timeout here counts iterations
rather than seconds, one such probe would hang `start` straight past the
readiness deadline it exists to enforce.

Both commands apply the same distinction to the pidfile itself: a pid number
outlives the process that held it and is eventually handed to something
else, so `ps` has to confirm the recorded pid is this script's uvicorn on
this port before either command believes it. `stop` kills only a pid that
passes, and removes a pidfile that does not without sending it a signal.
`start` clears such a pidfile too, rather than reading a stranger's pid as a
wedged server — that mismatch used to leave a crashed run refusing every
later `start`, on a port that was free, until someone thought to run `stop`.

### What the gate server is, and what it is not

`serve.sh` starts a server with `LOCAL_DEV_MODE=1`, which seeds the dev user
as an admin so every admin page renders without minting a cookie — that is
the whole point: a gate cannot audit a page it cannot reach. It is
also the reason the server is a disposable test fixture and never anything
else. It binds `127.0.0.1` only, runs with `TESTING=1`, mints an ephemeral
`JWT_SECRET_KEY` per start, and writes to its own `output/data-<port>`
directory that the next `start` deletes. Never point it at a real
`DATA_DIR`, never bind it to another interface, and never leave it running
after a gate run (`serve.sh stop`) — on a shared or port-forwarded host,
anyone who can reach the port is an admin on it.

Two things follow from `start` deleting that directory on every run. It
takes a lock on the port (`output/start-<port>.lock`) for the length of the
start, so two sessions racing on one port cannot both pass the "is anything
running?" checks and then delete the directory the other is filling — the
second is refused and told to pick a port of its own. And it will only
empty a directory it created itself: `AGNES_GATES_DATA_DIR` moves the
server's state somewhere else, but a directory without this script's
`.agnes-gate-data` marker in it stops the run instead of being recursed
into, because the paths a mistake reaches for are exactly the ones whose
contents nobody wants deleted. A relative `AGNES_GATES_DATA_DIR` is made
absolute against the directory you ran `serve.sh` from, once, before
anything reads it: `start` prepares that directory from where you are
standing but hands it to a uvicorn it has `cd`ed to the repository root
first, so a value left relative would have named the wiped directory and
the written one separately.

Failures write an
HTML report under `web/gates/output/report/` (`pnpm --dir web exec playwright
show-report gates/output/report`). CI uploads the same files as the
`frontend-gates-output-<shard>` artifacts (a full run has two shards, `1` and `2`; a selective pull-request run has one).

## Every page must land on itself

Playwright follows redirects silently, so a gate that only navigates proves
nothing: a page whose feature switch is off answers `302 /`, and the run
would audit the **home page** under the gated route's name.
`assertLanded` (`web/gates/lib/render.ts`) therefore asserts that
`location.pathname` is the path that was requested, on every per-page gate, and
names the two ways it can fail:

- a bounce to `/login` means the dev-mode session did not take — check
  `LOCAL_DEV_MODE=1` on the server;
- a bounce anywhere else means the route is gated off, aliased, or
  unavailable on this backend.

That second case has exactly two honest answers, and "loosen the check" is
neither. Either turn the switch on in `serve.sh` — it already sets every
off-by-default *page* switch it needs:

```
AGNES_KNOWLEDGE_DIGESTS_ENABLED  AGNES_NEWS_ENABLED  AGNES_STUDIO_ENABLED
AGNES_AGENT_PROFILES_ENABLED     AGNES_MCP_CONNECTOR_UI_ENABLED
AGNES_CHAT_ENABLED               AGNES_CONTRIBUTE_SKILL_ENABLED
AGNES_STORE_MODERATION_ENABLED
```

— or give the page a `skip` in its `gate` record whose reason says what would
unblock it. A new switch shows up as a red gate naming the route, which is
the intended failure mode: a page that silently stopped being gated is the
thing this check exists to prevent.

The check runs **twice**, and the second time is the one that counts. The
first runs the instant the document loads; the page then settles — fonts,
an optional `waitFor` selector, a fixed delay — and only after that does
anything get measured or audited. A client-side redirect fires inside
that window: `/skills` bounces to `/library` unless it is entered as a deep
link, and it is a manifest `skip` for exactly that reason. A path that was
right only before the wait is evidence about nothing, so `gotoSettled` —
the one entry point the per-page gates navigate through — repeats the assertion
where the measurement actually happens. Its message says which of the two
phases failed, because the remedies differ: a redirect *on load* is a
switch or a `skip`, a redirect *after settling* is a script on the page.

Landing on the path is necessary and not sufficient: an **error page keeps
the pathname**. A route that starts answering a rendered 500 satisfies
`assertLanded` and would be audited by axe as if it were the page — a green
gate over a broken route. Every per-page gate navigates through one helper,
`gotoPage`, which requires a response, the requested path, and a status
below 400 before anything is measured. Keeping it in one place is the point:
the gates cannot drift into checking different amounts.

## The rendering contract

Viewport 1280×800, device scale 1, reduced motion, light colour scheme,
`en-US`, UTC, page clock installed at `2026-01-01T12:00:00Z`. It is defined
once, in `web/playwright.config.ts`. Changing it invalidates every recorded
a11y baseline, so do not.

**One theme, deliberately.** The app ships `paper` (the default),
`blue`, `navy`, `dark` and `auto`; the gates measure `paper` under
`prefers-color-scheme: light` and nothing else. That is a scope decision,
not an oversight, and it is worth stating because a green accessibility
gate does not mean "accessible in every theme": a contrast regression that
only exists in `dark` passes here. The cost of the alternative is what
keeps it out — a theme axis multiplies every allowlist entry (which is
pinned per element, per page) by the number of themes, for a set of findings that is identical between themes except in
the contrast rules. When a theme regression is worth gating, the cheap
shape is a second accessibility pass under one more theme restricted to the
contrast rules, not a full matrix — a page's structure is the same in all
five.

## The gate manifest (`web/pages/` + `web/gates/config.json`)

The manifest is assembled from the `gate` record of every `web/pages/<page>.json`
plus the viewport in `web/gates/config.json`
(`app/web/page_registry.py::gate_document`, `web/gates/lib/pageRegistry.ts`).
Generated by `scripts/list_web_routes.py --write`, which writes each page's
`gate` record back into its own file; tuning fields survive regeneration, dead
pages are dropped.

The generator finds pages by the response class the route **declares**,
because that is the only one FastAPI records on an `APIRoute`. A handler
that returns a `TemplateResponse` without `response_class=HTMLResponse`
inherits the app's JSON default, so it would be missing from the manifest
*and* reported as no drift — the one way to ship a browser page that no gate
has ever visited. `undeclared_html_routes` closes that: a route whose
handler builds a `TemplateResponse` or an `HTMLResponse` — in its own body
or in a helper defined beside it, since a page handler is often a thin
wrapper around a shared renderer — while declaring neither fails the
generator and `tests/test_web_pages_manifest.py`, naming
the route and the missing keyword — including under `--write`, which is
when it matters most: regenerating is what you run after adding a page, and
the manifest cannot carry the one page it cannot see, so `--write` writes
the manifest it can and still exits non-zero naming the route. A handler that only returns a
`RedirectResponse` is an alias, not a page, and is correctly in neither
list.

**Parameterized routes.** A path with a `{...}` segment (a detail page — a
data package, a semantic-layer model) is never added to the manifest
automatically: nothing in `app/web` names the concrete entity a template's
page needs to render, only a human writing a `seed` module can. The template
stays the manifest's own lookup key (`/admin/data-packages/{package_id}`,
the same spelling FastAPI's route and the `route` record use), and a
templated entry survives regeneration only when it already carries BOTH a
live route AND a `seed` — an unseeded or dead templated entry is dropped
exactly like a stale literal page (`merged_manifest`/`drift` in
`scripts/list_web_routes.py`; see `html_param_page_paths` for how a live
route is found).

A `seed` module's `seed(page)` returns the concrete path it made reachable
(`{ path: '/admin/data-packages/pkg_123' }`) for a templated entry — a
parameter-free page's seed returns nothing, since its own `path` is already
concrete, unless the page's real state depends on its query string. Then the
seed returns the path with that query (`cli-auth-form.ts` returns
`/cli/auth/start?port=54321&state=…`, which renders the authorization form
instead of the invalid-link view a bare path gets; `skill-builder.ts`
returns `/skills?type=skill`, the builder's deep link, where a bare `/skills`
bounces to the Marketplace). The returned value must be a path on the gate
server, never a URL. The template match uses its pathname only; the query
rides along in the navigation, and both landing checks require the landed
pathname to equal it and every query parameter the seed asked for to carry
exactly the values it asked for, so a redirect that strips the query fails the gate rather than
auditing the bare page. `runSeed` (`web/gates/lib/render.ts`) is the one place a spec
asks for that path: it caches the answer per `Page`, so the seed itself runs once, and
throws when a seed's returned path does not match the entry's own
template — the guard against a gate silently auditing some OTHER route
under this one's name. A templated entry with no `seed` at all throws the
first time a spec asks for it: a template is not a URL, so with nothing to
seed there is nothing to render.

Add one by writing `web/gates/seed/<name>.ts`, adding the entry to
its `gate` record by hand (`{ "seed": "<name>" }`), then running
`scripts/list_web_routes.py --write` to fold in whatever else changed elsewhere — it preserves a seeded
templated entry but never invents one. Mind instance-wide state doing it:
`serve.sh` keeps one `DATA_DIR` across runs, so whatever an entity a seed
creates lasts, and a page that lists everything the instance holds (the
Library's `/data-packages`, `/library`, `/memory`) can pick up a row a
DIFFERENT seed created — see `library-connected.ts`'s own docstring for the
same problem from the other seed's side. A seed whose entity shows up on
another page therefore also runs from `web/gates/instance.setup.ts`, a
Playwright setup project every spec depends on, so the state exists before
the first page renders rather than whenever the runner reaches the seeded
entry; the entry's own `seed` then finds it (seeds are idempotent) and returns
its path. `data-package` is the one today. Without it, a listing page's a11y
baseline depends on test order — recorded with the package's card, failing
on the empty state's link whenever that page ran first.

| Field | Meaning |
|---|---|
| `skip` | The page is not gated; the text says why and what would unblock it. |
| `reason` | Why the record departs from the defaults. |
| `settleMs`, `waitFor` | Extra wait after `load` for fetch-populated content (default 300 ms). |
| `seed` | Name of a module in `web/gates/seed/` whose `seed(page)` puts data behind the page before it is measured. It runs under the fixed clock in the dev-mode session, so it can use `page.request` (the browser context's cookies come along) or drive the UI with `page.goto`. It runs **once per page**, not once per navigation. Required on a templated (`{...}`) path — see *Parameterized routes* below — where it returns the concrete path it made reachable; optional and return-nothing on a parameter-free page. |
| `redirectOnly` | Written by `--write`, never by hand: the handler only redirects, so the page is skipped. A stale value is reported as drift. |

Most manifest entries carry the full gate. A templated entry such as
`/admin/data-packages/{package_id}` is gated through its seed. Every entry with a `skip` says why it is not
gated — most render nothing to audit, while `/documentation/api` renders but is too tall for
any per-page gate to finish or stabilise. The
totals move as pages are added and skips are repaired, so this page does not
state them; count them from the manifest:

```bash
python3 -c "from app.web.page_registry import gate_document;p=gate_document()['pages'];print(len(p),'entries',sum(1 for x in p if not x.get('skip')),'fully gated',sum(1 for x in p if x.get('skip')),'skipped')"
```

The kinds of exception, each with an example:

- **redirects and aliases with no page of their own** — `/`,
  `/dashboard`, and the permanent aliases like `/admin/groups` →
  `/admin/access` or `/stack` → `/library`. The target is gated under its
  own path; gating the alias would audit that target twice under a name it
  does not have.
- **inverted by dev mode** — `/login` and `/first-time-setup` render
  only for a visitor who is *not* signed in, and `LOCAL_DEV_MODE=1` seeds
  an admin session, which is the same thing that makes every other page
  renderable. `/login/email` and `/login/password` do render and are gated.
- **off behind a switch the gate server does not set** — the two
  `_debug` routes (`DEBUG=1`) and `/admin/linked-apps` (`data_apps.enabled`).
- **self-referential** — `/admin/activity` is the audit log of the
  instance's own activity, and every page view the gates make is audited,
  so the table gains rows while the gates measure it.
- **too tall** — `/documentation/api` renders correctly but is ~120,000 px
  tall, too tall for a per-page gate to finish.

## The accessibility allowlist only shrinks

`web/gates/a11y-allowlist.json` is the recorded baseline — 406 findings
across 69 pages, as of the last re-record. Those two numbers move with every
recording pass, so read them from the file rather than from here when it
matters:

```bash
python3 -c "import json;d=json.load(open('web/gates/a11y-allowlist.json'))['pages'];print(len(d),'pages',sum(map(len,d.values())),'findings')"
```

From then on:

- a **new** finding fails the gate — fix the page;
- an allowlist entry whose finding **disappeared** fails the gate — delete
  the entry;
- an entry for a page that **no longer exists, or is now skipped**, fails
  the gate — delete it.

The file grows in exactly one case, the inverse of that last bullet: a page
**entering the audit** — a route that is new, or one whose skip has been
lifted — has no baseline yet, so its first recording *is* its baseline. It
is measured the way every other page's was and is bound by the three rules
above from the next run on. `/admin/users` is the worked example: its skip
named a product defect, and fixing that defect brought the page back into
the gates; its one real finding (a nameless per-row toggle) was fixed at
source and the paper theme's token findings became its baseline. What the
case does not license is widening the baseline of a page already in it — a
new finding there fails the gate and the fix is the template, as above.
Record the baseline in the commit that adds or unskips the page, with real
reasons, so it arrives with the page instead of accumulating unexplained.

To re-record after fixing a batch of findings: `pnpm --dir web
gates:record-a11y` against a running server, then read the diff of the
allowlist before committing. A recording pass writes exactly the pages the
manifest has: a page whose `gate` record went away is dropped rather than carried
over, and a page still listed whose test did not run in that pass — a
`--grep`-filtered or interrupted run — keeps the entries it had, since that
baseline was measured, just not re-measured now. Recording stamps every new entry with a
placeholder reason; replace it with what the finding actually is before the
entry is committed. A reason is not a formality — it is the difference
between a baseline you can shrink deliberately and one nobody dares touch.

The gate installs the fixed clock and runs axe in **legacy mode**
(`setLegacyMode(true)`), which is load-bearing rather than a compatibility knob. The default path walks into
every child frame; a frame sandboxed without `allow-scripts` — the
`srcdoc` news preview on `/admin/news` — can never run the injected axe, so
`analyze()` waits on a reply that never arrives and the gate hangs rather
than fails. Legacy mode audits the main frame and same-origin frames, which
drops nothing we own: the only cross-origin frames here are an
opaque-origin sandbox and a third-party embed, neither auditable nor ours
to fix. The iframe *element* stays in scope either way, so `frame-title`
still fires on it — excluding the frame instead would have swallowed that
finding, which is how the missing `title` on the news preview was found.

What the baseline is made of:

The table is the historical baseline of 614 findings, recorded before the
primary moved to `#0369a1`; the current allowlist is smaller (see below).

| Cause | Entries |
|---|---|
| The paper theme's muted text token (the `#64748b`–`#888888` slate greys at 4.0–4.4:1 on near-white) | 308 |
| The theme's primary `#0284c7` (4.1:1 on white) on button fills and links | 199 |
| Semantic status colours (success/warning/danger) just under 4.5:1 on their tinted grounds | 42 |
| Third-party CodeMirror internals | 18 |
| Scrollable regions with no keyboard focus target | 11 |
| Everything else — the shared nav rail's icon-only user-menu button, one link distinguished by colour alone, one `role="tablist"` whose children are plain buttons, one deliberately nested control inside a `<summary>` | 4 |

Nearly all of it is three design-token decisions and one third-party
widget, not 582 page bugs: change the contrast of the primary, muted and
status tokens once and the allowlist loses 549-odd entries in a single
commit. The primary went first: moving it to sky-700 `#0369a1` (5.9:1) took the
allowlist from 614 findings to 406 in one re-record, and the table above
is the baseline as it stood before that.

## Adding a page

1. Add the route record (see [`frontend-spa.md`](frontend-spa.md) → *Adding a page*).
2. `.venv/bin/python scripts/list_web_routes.py --write` and commit the manifest.
3. Run the gates. A redirect failure means its switch is off — add it to
   `serve.sh` or `skip` the page with a reason. An accessibility failure
   means fix the page — the allowlist does not grow for a page that
   already has a baseline. A page arriving for the first time has none;
   record one, as above.
