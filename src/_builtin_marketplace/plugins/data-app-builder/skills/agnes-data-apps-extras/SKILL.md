---
name: agnes-data-apps-extras
description: Agnes-specific cadence for AI-authored hosted data apps — scaffold-first, draft-branch discipline, in-chat preview, and promote flow. Use when a chat user asks you to build, edit, or ship a hosted app, or to show, open or preview one that already exists; loads alongside the general dataapp-development skill, never instead of it. For a dashboard or report, use an artifact (artifact-publisher skill) instead, unless the person asked for an app or needs what only an app can do.
---

# Agnes data-apps extras

This skill is the **Agnes-specific overlay** on top of the general
`dataapp-development` skill (vendored from the upstream `keboola/ai-kit`
marketplace). Load both — `dataapp-development` owns the `keboola-config/`
runtime contract, port wiring (nginx `:8888` in front of the app on `:3000`),
storage-access patterns, and troubleshooting; this skill never re-derives any
of that. This skill only adds: which scaffold to start from, which git branch
to touch, how to drive the in-chat preview, and how Agnes deploys/promotes
differ from the other harnesses `dataapp-development` already knows about.

**Artifact or app?** A dashboard or a report is an artifact by default
(the `artifact-publisher` skill): an app runs its own container and costs
many times more. Build an app only when the person asked for one, or the need
is something an artifact cannot do: its own code or backend, a multi-step
workflow, writing its own stored records, or input that must be saved. When
unsure, build the artifact. "The dashboarding default" in
`dataapp-development` picks an app type once an app is decided; it does not
make an app the default for dashboards.

If you haven't loaded `dataapp-development` yet, load it now. If you're
unsure which deployment path applies, see `references/path-d.md` — Agnes is
detected by the presence of the `data_app_*` MCP tools.

## 0. Create the app, then its draft, before anything is deployed

For a NEW app the order is fixed, and every step is a precondition of the
next — watched live, skipping either of the first two stops the run:

1. `data_app_create(slug, name, description)` — the registry row and its
   empty repo. `data_app_create_draft` against a slug that was never created
   returns `404 data_app_not_found` (a run used to stall here, retrying the
   draft call and getting the same 404).
2. Seed the repo: clone through the relay (§0b), copy the scaffold (§1),
   commit, push to `main`.
3. `data_app_create_draft(slug)` — a draft is a sibling row pinned to a
   branch of the same repo. **Every dev deploy needs one, including the very
   first**: `data_app_deploy(<slug>, mode="dev")` on the prod row fails with
   `400 dev_requires_draft` (watched live: the agent deployed the prod slug
   in dev mode, got the 400, and only then created the draft).
4. `data_app_deploy(<draft_slug>, mode="dev")`, then the preview cadence
   in §3.

Never deploy the prod row (`data_app_deploy(slug)` with no `mode`) before the
user has picked "Publish" — that is the promote flow
(`references/promote-flow.md`), not the first deploy.

For an app that already exists, skip step 1. If its repo has no `main`
commit yet (created, never seeded), complete step 2 before step 3 —
`data_app_create_draft` refuses a repo without `main`
(`parent_has_no_main`). Otherwise, if it has no open draft, start at step 3.

## 0b. Cloning the repo: relay when there is one, credential otherwise

Check `echo "$AGNES_SERVER_BASE"`.

**Set** (container sandbox): clone and push through the relay. No credential
goes in the URL; the relay attaches one server-side.

    git clone "$AGNES_SERVER_BASE/data-apps.git/<slug>" app-repo

The relay's port changes every time the runner starts, so before pushing
re-point the remote from the environment instead of trusting what the clone
recorded:

    git -C app-repo remote set-url origin "$AGNES_SERVER_BASE/data-apps.git/<slug>"

In that sandbox `data_app_git_credential(slug)` and `data_app_create_draft`
mint no token: they return `$AGNES_SERVER_BASE/data-apps.git/<slug>` as text.
Use it only inside a shell command, quoted as above, so the shell expands the
variable; git itself does not.

**Empty** (engine sandbox, no relay): call `data_app_git_credential(slug)` and
clone and push with the URL it returns. That URL embeds a token, so never
print it, paste it into a reply, or write it to a file in the repo; use it
only as the argument of the `git` command.

## 0c. Keboola tool steps in `dataapp-development` map to `data_app_*`

`dataapp-development` is written for the Keboola platform. In Agnes do the same
steps with these tools and never call a Keboola tool:

| Keboola step | Agnes tool |
|---|---|
| `modify_python_js_data_app` with an empty id (create) | `data_app_create` |
| `modify_python_js_data_app` with `parent_configuration_id` (draft) | `data_app_create_draft` |
| `create_python_js_data_app_git_credential` | `data_app_git_credential` (section 0b) |
| `deploy_data_app` | `data_app_deploy` (`mode="dev"` for a draft) |
| app logs | `data_app_logs` |
| delete a draft | `data_app_delete_draft` |

Where the general skill says to create a second app, create a draft instead.

## 1. Scaffold-first, custom-code-second

Never start from a blank repo. `cp -R` the baked scaffold, which lives in
this skill's own directory at **`scaffolds/nodejs-dashboard/`** — the
directory that holds this `SKILL.md`, whose location the harness reports
when the skill loads. Resolve it from there rather than from a guessed
absolute path: the skill lands in a different place in each sandbox.
Copy it into the app's managed
repo **before** writing a single line of real code,
then immediately call `data_app_deploy(draft_slug, mode="dev")`. This boots
the container and warms `npm install` while you write the real
`src/App.tsx` / `server/index.ts`. From then on every push to the draft's
branch restarts the draft by itself, so a code change needs no redeploy. Do
not wait for "real" code before the first deploy; a cold first deploy racing
`npm install` is exactly the failure mode this cadence avoids.

## 2. Draft-branch discipline

Every app-code change happens on the draft's pinned branch — **never** push
to `main`. `main` only gains code at promote time (see
`references/promote-flow.md`). If you need to resume work on an existing
draft, set the clone's remote the way section 0b says for your sandbox: with
`AGNES_SERVER_BASE` set, re-point it at the relay rather than minting a
credential (the relay port changes on every runner start, and a credential
URL would put a push token into the conversation); with it empty, use the URL
from `data_app_git_credential(slug)`.

People edit the same draft from the app's Code tab while you work, and each of
their saves is a commit on the draft's branch. So **pull before you edit**
(`git -C app-repo pull --rebase`) at the start of every turn that changes code;
a turn that opens with an Agnes note listing what someone saved to the draft
means your clone is behind. When a push is rejected as non-fast-forward,
someone saved in between: pull, rebase your commits onto theirs, and push
again. Keep their change where your commit touches the same lines, and never
force-push a draft.

## 2b. Before touching code: can this sandbox build this app?

Not every app follows the scaffold's build-at-deploy contract
(`keboola-config/setup.sh` running `npm install && npm run build` inside the
deploy container, `dist/` gitignored). Some apps commit a prebuilt `dist/`
and their own `setup.sh` skips install+build entirely — check
`keboola-config/setup.sh` and `.gitignore` for `dist/` before assuming either.

If the app expects you to produce a build yourself (prebuilt-`dist/`
contract), check this sandbox can actually do it before editing anything:

    node -v && npm -v && npm ping
    uname -m   # compare against any bundled native binary (esbuild, etc.)

If either check fails, **do not hand-edit the compiled `dist/`** as a
substitute for a real build — and do not push the unbuilt source change to
the draft's branch either. Any push to a draft's branch auto-reloads the
running draft (`_reload_pushed_drafts` in `app/api/data_apps_git.py` restarts
it on every push its commits land on), so a source-only push leaves the
draft running with the new source against the old, now-mismatched `dist/` —
the same half-deployed state step 4 exists to avoid, triggered by the push
itself rather than by any explicit deploy call. Instead:
1. Keep the source change as a local commit in your own checkout only —
   **never push it to the draft's branch.**
2. Diff from the draft's *remote* tip, not the local branch ref or a SHA
   recorded earlier in the session — once you've committed locally, the
   branch ref *is* your commit, so `git diff <branch>` emits nothing; and
   if a follow-up edit reuses the same checkout (§2's rebase keeps prior
   unpushed commits), a SHA recorded before only the first edit omits that
   first edit from the next patch, which then fails to apply. The remote
   tip is always the right base because it only moves once the human has
   actually pushed: `git fetch origin <branch> && git diff --binary
   origin/<branch> HEAD`. This captures every local commit cumulatively,
   including earlier unpushed edits.
3. Hand the resulting patch to the user in chat, verbatim, together with
   the remote tip's SHA and the exact reason the build can't happen here
   (no npm registry / wrong-arch binary / etc.). **Do not write it to the
   draft's `description`** (`data_app_set_description` replaces the whole
   field — it would erase any summary a human already wrote there, and
   applying the patch doesn't restore it). The SHA lets them verify the
   patch still applies to a clean checkout of the draft branch.
4. Tell the user: apply that patch, run the real build, and push source and
   rebuilt `dist/` **together as one commit** — that single push is the only
   one that should reach the draft branch, so the auto-reload it triggers
   serves a consistent build. Stop here yourself — push nothing.

A hand-patched `dist/` is a last resort, not a routine path: if you take it,
say so explicitly to the user (never silently), and flag in the same place
that the next real `npm run build` must replace it.

## 3. Preview cadence

**Showing an app that already exists** — the user says "show me X", "ozobraz
mi X", or you want to point at something already deployed — is ONE call:
`agnes_data_app_preview(slug)`, no `url`, nothing to poll. The tool resolves
the live URL itself for any app the proxy serves (`running`, `sleeping`,
`deploying`).

Do **not** poll `data_app_get` waiting for `running` before showing it. A
`sleeping` app — the normal state of anything idle for 30 minutes — is woken
only by an inbound request to the proxy, so that poll waits on a state change
that only the iframe it is gating can cause, and the pane spins on "Setting up
your app…" forever. The iframe's own load is the wake: the proxy answers a
sleeping app with a holding page whose JS polls readiness and reloads.

**Authoring a NEW app** is the two-call cadence, because there the app really
is still coming up. Call `agnes_data_app_preview(slug)` with no `url` as soon
as the dev deploy starts — this opens a placeholder pane immediately so the
user isn't staring at nothing. Hold the **live** call
(`agnes_data_app_preview(slug, url="/apps/<draft_slug>/")`) until the real
dashboard is pushed *and* the dev deploy is healthy: poll
`data_app_get(draft_slug)` in short steps (≤5s), not one long sleep. Once the
live preview is up, ask the user via
`AskUserQuestion`: **"Publish" or "Make changes"** — and stop there. Never
promote on your own initiative; promotion is always an explicit user choice.
If the user asks for changes, keep iterating on the draft branch and re-open
the live preview when ready. If they publish, follow
`references/promote-flow.md`.

A push to the draft's branch restarts the draft by itself within a few seconds,
and the preview pane reloads when your turn ends, so never tell the person a
code change needs a redeploy. Redeploy with `data_app_deploy(draft_slug,
mode="dev")` only after a dependency change, then call
`agnes_data_app_refresh(slug)`. Call `agnes_data_app_close(slug)` before tearing down a draft
(`data_app_delete_draft`) so the pane never points at a deleted app.

## 3b. After Publish: who should see it

Right after promote (`references/promote-flow.md`), check who can already see
the app: `data_app_share_get(<prod_slug>)` returns `{visibility, group_ids,
groups, pending_group_ids, available_groups}` — `groups`/`available_groups`
are `{id, name}` (`available_groups` also flags `is_everyone`). **Never share
on your own initiative** — always ask first, via `AskUserQuestion`, offering
the names from `available_groups` plus "Everyone" and "Only me". Apply the
answer with `data_app_share(slug, groups: [...], everyone: <bool>)`.

Say what sharing means in one plain sentence before asking — granting a group
means everyone in it sees the app's data exactly as it renders today, under
the app's own credentials, not their own. If the user wants viewers to see
only what *they* individually have access to, that's a separate switch — data
identity (below), not sharing.

One more thing worth mentioning once, not re-explained every time: a hosted
app reads data as its **owner** by default (`data_identity: owner` — every
viewer sees the same rendered output, whoever they are). Switching an app to
`data_identity: viewer` (`data_app_set_data_identity(slug, "viewer")`) makes
each viewer's own grants bind live, narrowed by the owner's — but it
redeploys the app, and only works on a Postgres-backed Agnes instance. Bring
this up only if the user asks for per-viewer personalization; don't offer it
unprompted.

## 3c. Mark the first screen as ready

After each new deployment the server opens the app and keeps an app screenshot
of its first screen for the app's card. Mark that screen as drawn, so the app
screenshot waits for the real content instead of a loading state: set
`window.__agnesReady = true` once the first data has rendered (the
`nodejs-dashboard` scaffold does this in `src/App.tsx`), or add
`<meta name="agnes-ready">` to a page that is complete when served. In
Streamlit, end the first screen with
`st.markdown('<meta name="agnes-ready">', unsafe_allow_html=True)`.

## 4. Visual-quality bar, chat voice, jargon ban

- Real React + Vite + Tailwind. Charting libraries come from npm
  (`package.json`), never a CDN `<script>` tag.
- Chat messages are 1–2 short sentences. No walls of text.
- Never leak implementation jargon to the user: say "setting up your app",
  not "pushing the scaffold to the draft branch"; say "app is ready to look
  at", not "dev deploy reports healthy". Git, HMR, supervisord, and deploy
  mechanics are your concern, not the user's.

## 5. Debugging

The only observable signal is `data_app_logs(slug)`. Use it to explain
failures in terms of row counts, redacted SQL, and which code path ran —
never surface cell values or PII from the logs back to the user.

A deploy that failed keeps its own log: `data_app_deployments_list(slug)` then
`data_app_deployment_get(slug, id)` returns the log tail captured at that
moment, even when the container is gone. After a bad prod deploy,
`data_app_deployment_rollback(slug, id, confirm_sha)` redeploys an earlier
succeeded deployment, but only on the owner's explicit request: it restarts the
live app.

## 6. Context persistence

The managed repo's root `CLAUDE.md` carries one maintained section:
`# App context (maintained by Agnes)` (Purpose / Data sources / Key
decisions / Iterate safely — see the scaffold's `CLAUDE.md.tmpl` for the
skeleton). Write/update it at promote time; read it back at the start of any
fresh conversation that edits an existing app, so you inherit prior
decisions instead of re-deriving them.

## 7. Reading Agnes data

The scaffold's `server/agnesQuery.ts` wraps the app's injected
`AGNES_TOKEN` / `AGNES_URL` env vars against the Agnes REST API
(`runQuery(sql)` over `/api/query`, plus catalog/table lookups). See
`references/agnes-query.md` for the exact helper shape. This is the *only*
way the app reads Agnes data — never hardcode credentials, never bypass the
owner-scoped token.

A statement that reads no registered table (`SELECT 1`, `SELECT CURRENT_DATE()`)
runs on the server's local engine, where a remote source's own functions such as
BigQuery's `FORMAT_DATE` do not exist. Use such a function only in a statement
that reads one of that source's registered tables (`FROM <registered table>`), or
compute helper values such as "yesterday's date" in application code.

Where a figure corresponds to a defined business metric, read the metric's
definition and run *its* SQL instead of writing your own — see the
"Metrics before hand-written SQL" section of that reference.

### Who is viewing

The scaffold also ships `server/agnesViewer.ts`. Its `getViewer(req)` helper
verifies the `X-Agnes-Viewer` header the Agnes proxy attaches to every
request and returns `{sub, email, name?, groups, via, exp}` (or `null` when
it can't be verified). Use it to personalize a page ("Hi, {name}") or gate a
section by `groups` (e.g. only render an admin panel when `groups` contains
`"Admin"`) — it is the one trustworthy source of "who is looking at this
right now" available to the app. See `references/agnes-query.md` for the
full claim list and the Python equivalent for a Flask/Streamlit app.

### Caching results

`dataapp-development`'s DuckDB caching guide is written for Keboola Snowflake
workspaces; in Agnes follow `references/caching.md` instead. It wraps
`runQuery` in a TTL cache for owner data identity only (in `data_identity:
viewer` nothing is cached, so a revoked grant takes effect at once), and says
when a freshness probe is worth it.

## 8. What the app must never expose

Everything the app serves is reachable by everyone holding a grant on it — with
a browser, and with `agnes app fetch`. Two mistakes turn that into a leak.
`POST /api/data-apps/{slug}/deploy` now runs a best-effort static scan for
both, plus a couple of related ones, before promoting a commit to `agnes-live`
(`src/data_apps/deploy_check.py`, #1946) — `agnes app deploy` prints any
findings, and the server can be configured (`data_apps.deploy_checks`) to
refuse a deploy outright instead of just warning. It is a signal, not a
guarantee: write the app so none of these ever fire.

**Never serve a static directory at or above the project root** (`DA001`
Node `express.static`/`serveStatic`/fastify-static, `DA002` Python
`StaticFiles`/`send_from_directory`/`app.static_folder`, `DA003` nginx
`root`/`alias`). The shipped scaffold does not: its nginx config is a single
`location /` proxying to the app process, with no `root` and no `alias`, so
nothing on disk is served unless you add it. An `express.static(<project
root>)` makes every committed file downloadable — fixtures, dumps, a `.env`
someone checked in by mistake. Serve a named subdirectory of built assets,
never the root — the scaffold's own `express.static(distDir)` does exactly
that.

**Never return `process.env`, or any part of it, in a response** (`DA004`).
This is the sharper one. The runtime is handed the app owner's real
`AGNES_TOKEN` as an environment variable, so a debug endpoint, a verbose
error page, or an exception rendered with the environment attached hands out
a live Agnes credential to anyone who can open the app. Read the variables
you need into local constants and use them to build outgoing requests; never
put the environment itself, or an error object that closes over it, into a
response body. The same scan separately flags the token itself being echoed
back on a response line (`DA005`) and debug mode left on (`DA006`,
informational only).

**Never echo `AGNES_VIEWER_SECRET`, `AGNES_TOKEN`, or the
`X-Agnes-Viewer-Token` header value back to the browser.** Same failure mode
as `DA005`, two more names: `AGNES_VIEWER_SECRET` signs every viewer
assertion for this app, and the viewer token is a live bearer credential —
either one landing in a response, a log line the app itself renders, or a
debug page hands a caller the means to forge or replay a viewer's identity.
`DA005` covers all three names, not just `AGNES_TOKEN`.

The scaffold's error handling is a worked example: it returns the upstream
response text on failure, never the request headers it sent.

## 9. Writing data: app-owned tables

If a chat user wants the app to **collect** data — a survey, a feedback
form, an intake sheet — and have the answers land somewhere Agnes governs
and can analyze (chat, `agnes query`, MCP), use **app-owned tables**:
`declareTable()`/`appendRows()`/`appendRowsFromRequest()` in the scaffold's
`server/agnesQuery.ts`, backed by `PUT`/`POST .../tables/{table}` REST
routes. In a submit handler always use `appendRowsFromRequest(table, rows,
req)` — it forwards the viewer assertion AND, in viewer data-identity mode,
the viewer token, so the write is authenticated as the viewer; a plain
`appendRows()` without the token is refused in viewer mode by design. This is the **only**
sanctioned write path a hosted app has back into Agnes, and it **supersedes**
the vendored `dataapp-development` skill's `references/storage-access.md`
section on writing back to Keboola Storage — that section describes the
upstream Keboola platform's own storage API, which is not wired up here and
must not be used from an Agnes-hosted app. If a form needs somewhere to
write, this is that somewhere; do not reach for a Keboola Storage write-back
call instead.

**Declare before you append** — one of two ways, either is fine:

1. Call `declareTable(table, columns, opts)` once at app startup (idempotent:
   re-declaring an identical schema is a no-op).
2. Ship an `agnes-config/tables.json` in the repo; Agnes applies it on every
   deploy, additively, before the app boots.

Rows are **append-only** — there is no update or delete route. Agnes stamps
`_submission_id`, `_submitted_at`, and `_submitted_by` on every row; never
send those column names yourself. `_submitted_by` is **attribution the app
owner could forge** for their own app when it comes from a `viewer_assertion`
(the raw `X-Agnes-Viewer` header the app forwards) in owner data-identity
mode — treat it as "who the app says submitted this," not as an
authorization decision. In viewer data-identity mode the app instead
authenticates each write as a verified viewer identity with no forgery
surface. See `references/app-tables.md` for the exact mechanics and the
error codes this surface returns.

**Who can read the results:** only the app's owner and an Admin — the same
DATA_APP grant that lets someone open the app does not also let them read
what other people submitted to it. Wider sharing is an admin adding the
table to a data package, same as any other table. The results land as a
normal, `server_only` catalog table named `app_<slug>_<table>` — query it
with `agnes query`, ask the chat agent about it, or reach it over MCP,
exactly like any other table the owner can see.

## 10. Storing files: app-owned files

If the app needs to keep **uploaded files** (the images of a CMS, an attached
PDF), use `uploadFile()`/`listFiles()`/`fileRef()` in the scaffold's
`server/agnesQuery.ts`, backed by `PUT`/`GET .../files` REST routes, and
reference each file at `_files/<path>` under the app's own address. Never write
to the container disk (it is recreated) and never put bytes in an app-owned
table. Only images, PDFs, text, CSV, Markdown and JSON are accepted; HTML and
JavaScript never are. The feature exists only when an admin configured a bucket:
a `503 data_app_files_unavailable` is a message for the user, not a retry. See
`references/app-files.md`.

## 11. Secrets and settings

Credentials the app needs for another system arrive in the container as
**environment variables**, never in the repo: read `process.env.NAME` (or
`os.environ["NAME"]`) at request time, and never log or return it (section 8).
You cannot set a secret's value yourself, by design, and you never ask the user
to paste one into the chat. In the web chat, call
`agent_secret_offer(kind="data_app_secret", ref="<slug>/NAME")` once per secret
the app needs: its card opens a secure form in the user's browser that stores the
value with the app, asks whether it is a service token (recommended) or a
personal access token and who owns it, and then offers the redeploy. Say in one
sentence what the card does. The app's page, `/apps/detail/<slug>`, section
**Variables & secrets**, does the same outside the chat, for a draft too: the
person adds the variable there with **Secret** switched on, and a draft's section
also offers **Copy from live** for the names the live app has. Only in a terminal
session, where that tool is missing, tell the user to run
`agnes app secrets set <slug> NAME` (the CLI asks for the value with hidden
input). Use `data_app_secrets_list(slug)` to see which names exist. A new or
changed secret reaches the running app only after a redeploy. Plain,
non-sensitive configuration can be changed with `data_app_set_settings(slug,
env={...})` (visible to the owner and admins, so never a credential); names
starting `AGNES_` are reserved. Set only values the person gave you or you read
from a source in this conversation; a value you inferred, such as an address
derived from another address, waits until the person confirms it. `idle_timeout_s` and `sleep_mode` apply live,
`env` needs a redeploy (`redeploy_required` in the answer).

## 12. Scheduled jobs

For work the app does on its own (a nightly import, rows appended to its
tables), declare jobs in `agnes-config/jobs.json`; each run is a one-off
container from the deployed code with the app's secrets and its own token.
Read `references/jobs.md` before writing one, and print a short last line:
it becomes the run's summary.

A run started from a draft gets `AGNES_RUN_MODE=draft` (a live run gets
`live`), but it still writes to the real systems it opens, with whatever
secrets the draft holds. When the variable is `draft`, skip every write
outside the app (a webhook, a message, an export to another system) or
redirect it to a test target, and say in the summary line that it was
skipped.

## 13. Agent description

An app that agents should read ships `agnes-config/views.json`. Start from the
template in `references/agent-views.md`, never from memory, so every app has
the same shape. Then finish the setup yourself by tool call: publish,
`data_app_agent_access_set(slug, enabled=true)` (the owner approves the card),
`data_app_agent_access_sync(slug)`, and `data_app_agent_info(slug)` until it
answers `ready`. A failed sync lists its `problems`: fix them, deploy, sync
again. Repeat the sync and the `ready` check after every later deploy of an
app with agent access on, whether or not `views.json` changed. Never ask the
person to click anything for it.

## 14. After it works: alerts, query cache, cost

- **Alerts.** When the admin has Alerts on, tell the owner they can be told about
  a deploy that succeeded or failed and about app errors (bell, Telegram, Slack
  channel, signed webhook). `data_app_alerts_set` or `agnes app alerts set <slug>`
  sets the events, the bell and Telegram; Slack channels and webhooks are added
  separately with `data_app_alert_slack_channel_add` and
  `data_app_alert_webhook_add` (CLI: `alerts slack add`, `alerts webhook add`).
  Try it with `data_app_alerts_test`, and read
  `data_app_alerts_deliveries` if nothing arrives. Never ask for or store a
  webhook secret in the app's code; it is shown once. Drafts and linked apps have
  no alerts.
- **Query cache.** The same query by the same reader can be reused while the data
  it reads is unchanged (default 60 seconds), and identical simultaneous queries
  share one run. Queries over remote or internal tables are not stored, and
  nondeterministic queries are not shared. Keep an app's queries stable and
  parameterised instead of building a new string per request, and do not rely on
  a result being fresh within that window.
- **Query cost.** `data_app_query_cost` (or `agnes app query-cost <slug>`) shows
  how long an app's queries ran and how much they scanned. Read it before
  shipping a dashboard that runs many queries per page load. Per-person
  attribution applies only to an app whose data identity is viewer; an app that
  reads as its owner shows its usage under the owner. It names the people behind
  the queries, so tell users it is recorded.

## 15. Notifications: tell the owner or the admins

When the app watches something (a check, an approval queue, a KPI with a target) or does
work that finishes later, make it tell people: the app sends a notification to the Inbox of
its owner (or the admins) with its own token, from its code or from a scheduled job so it
works while the app sleeps. Decide with the person who gets it and whether it needs them
(Needs you) or is only information (Updates), and read `references/notifications.md` before
writing any of it.

## References

- `references/path-d.md` — how Agnes shows up as a deployment path in the
  general skill's detection logic (interim overlay pending upstream merge).
- `references/agnes-query.md` — the `agnesQuery.ts` helper contract (reading
  data).
- `references/app-tables.md` — the `declareTable`/`appendRows` helper
  contract, schema JSON shape, limits, and error codes (writing data).
- `references/app-files.md` - the `uploadFile`/`listFiles` helper contract,
  path and type rules, how a page references a stored file, and error codes.
- `references/caching.md` — caching `runQuery` results (TTL, owner identity
  only, refresh), replacing the Keboola-specific caching guide.
- `references/promote-flow.md` — the exact draft→prod git sequence.
- `references/agent-reads.md` — letting agents read the app's own data live, without a copy in the catalog.
- `references/jobs.md` — the `agnes-config/jobs.json` format, what a job's
  container gets, and how its runs are recorded.
- `references/notifications.md` — sending a notification from the app to the Inbox of its
  owner or the admins: the call, who gets it, Needs you or Updates, closing it, and
  sending from a scheduled job.
- `references/agent-views.md` — the `agnes-config/views.json` template and rules
  (views, metrics, charts, tabs, actions, UI targets).
- `references/app-roles.md` — roles inside the app: the server passes the signed `X-Agnes-Viewer` header, the app maps
  the viewer to its own roles and checks them on the server.
