---
name: verify-agnes-app
description: Launch a disposable local Agnes (FastAPI + Postgres app-state + built web bundle) from an empty data dir, drive it the way a user does through the browser pane, the worktree CLI and the REST API, and capture evidence that survives cleanup. Use to prove a change works in the running app, to reproduce a user report, or whenever a change is "verified by running it" — including chat UI and onboarding work.
---

# Verify Agnes by driving the real app

Agnes's rule is that a change is verified by running it, not by a new test.
This skill is how: start a throwaway instance, drive the feature the way a user
does, keep the proof, tear the instance down. The feature recipes live in
[`features/`](features/README.md); read its index before driving anything.

Everything below was run end to end on macOS with Homebrew Postgres. The
helpers live in `scripts/` next to this file and are run from the repository
root (the worktree you are verifying).

## Launch

Preferred, from the desktop app's Browser pane: `preview_start` with
`{name: "agnes-verify"}` (an entry in `.claude/launch.json`). It runs
`scripts/launch.sh`, which, from nothing:

1. refuses to start if port `9100` is already listening — that instance is
   not yours to drive, and if another launch already holds the run dir:
   the launcher keeps an exclusive lock on `launch.lock` for as long as it runs,
   so two sessions on the default port never share one Postgres directory. The
   second one waits or sets `AGNES_VERIFY_PORT=auto`, and does not run cleanup;
2. installs and builds the React bundle (`pnpm install --frozen-lockfile &&
   pnpm build` in `web/`, through `corepack` when it is on `PATH` so the
   repository's pinned pnpm runs rather than a global one; about 10 s; skip with
   `AGNES_VERIFY_SKIP_WEB_BUILD=1` only when `web/` is untouched and a bundle
   exists) — without it every React page renders "The web application bundle
   is not built"; a `web/node_modules` that is a link to
   another checkout is unlinked first, so the install never purges that
   checkout's modules;
3. creates a private Postgres cluster under the run dir (`initdb`, TCP only on
   `127.0.0.1:55100`, trust auth) and the `agnes` database; a `state/pg` whose
   `initdb` did not finish (no `pg.ready` mark and never started) is emptied and
   initialised again;
4. writes `instance.yaml` to a private `CONFIG_DIR`: `server.public_url`, and
   Artifacts on with the local-disk object store and reader host
   `artifacts.localhost`;
5. migrates Postgres to head (`python -m app.db_migrate`);
6. `exec`s uvicorn on `127.0.0.1:9100` with `LOCAL_DEV_MODE=1 TESTING=1
   DEBUG=0 AGNES_CHAT_ENABLED=true`, `DATA_DIR` and `DATABASE_URL` pointing at
   the run dir. The PID goes to `<run dir>/uvicorn.pid`. With
   `AGNES_VERIFY_AUTH=real` it starts without `LOCAL_DEV_MODE` and bootstraps
   the first admin instead; see [Real authentication](#real-authentication).

Without the desktop app, run the same script in the background:
`.claude/skills/verify-agnes-app/scripts/launch.sh` (it stays in the
foreground as uvicorn).

Run dir: `$TMPDIR/agnes-verify-<port>/` — `state/` (Postgres, `DATA_DIR`,
config, artifact blobs, CLI home and token) is disposable, `evidence/` is
kept. A second, parallel instance: `AGNES_VERIFY_PORT=9102` (Postgres moves to
`55102`, run dir to `agnes-verify-9102`) on every helper call; the Browser pane
entry is fixed to `9100`. One launch per port at a time: two launches racing on
the same port share one run dir. `AGNES_VERIFY_PORT=auto` derives the port
from the checkout path (`9110`-`9900`, step 10, printed by `scripts/port.sh`),
so parallel worktrees outside the Browser pane need no bookkeeping; set it the
same way on every helper call, and if the launcher refuses the port as taken,
pick one by hand.

One more switch on `launch.sh`, stopped by Cleanup:

- `AGNES_VERIFY_WEB_WATCH=1` keeps `vite build --watch` running after the
  first build (`<run dir>/web-watch.log`), so edits under `web/` reach the app
  on reload. The launcher always sets
`AGNES_MCP_INTERNAL_URL` to its own port, overriding any value in your shell, so
MCP tools call back into the instance they run on; a uvicorn you start by hand
on another port needs its own `AGNES_MCP_INTERNAL_URL=http://127.0.0.1:<port>`.

What `LOCAL_DEV_MODE=1` gives you: every request without credentials is
`dev@localhost`, a member of the seeded `Admin` and `Everyone` groups, and
counts as an interactive person session (routes that refuse a PAT accept it).
`TESTING=1` skips the `JWT_SECRET_KEY` and LLM-key startup checks. No real
sign-in, no LLM, no vault key.

### Real authentication

`LOCAL_DEV_MODE` answers every request as `dev@localhost` before any bearer
token is read, so a non-admin persona, a narrowed (`surface: stack`) token or
the 401 path cannot be checked in it. For those, launch with
`AGNES_VERIFY_AUTH=real` (the Browser pane entry `agnes-verify-real-auth`, or
`env AGNES_VERIFY_AUTH=real .claude/skills/verify-agnes-app/scripts/launch.sh`).
The launcher then:

- leaves `LOCAL_DEV_MODE` unset (with `UVICORN_ENV_FILE`, `SEED_ADMIN_EMAIL`
  and `SEED_ADMIN_PASSWORD`, which would bring it back or create an admin
  first, `SMTP_HOST`, so a persona invite is never emailed, and
  `AGNES_AUTH_PROVIDERS`, which could close the password door) and exports
  a `JWT_SECRET_KEY` generated once
  per run into `state/jwt.secret`. `TESTING=1` stays as in dev mode: it skips
  the LLM, chat and sandbox startup checks and forces the scripted builder stub
  (`app/api/builder_core.py`); its fallback JWT key is never used because the
  key is set;
- once `/api/health` answers, runs `scripts/bootstrap-admin.sh` in the
  background: the normal first-run `POST /auth/bootstrap` makes
  `admin@verify.localhost` the first admin with a password generated into
  `state/admin.password`, and its session mints the admin PAT into
  `state/cli.token`. Progress and errors go to `state/bootstrap.log`; Cleanup
  stops it if it is still waiting.

A run dir keeps the auth mode it was created in (`state/auth.mode`; a run dir
from before this marker counts as dev); launching it in the other mode refuses
with a pointer to Cleanup. Relaunching a real run that already holds
`state/cli.token` keeps its admin and skips the bootstrap; without it, the
helper first signs the admin in with `state/admin.password` and only then
tries the bootstrap, so a bootstrap whose PAT was never written recovers. If
the admin PAT stops working (revoked or expired), delete `state/cli.token` and
run `scripts/bootstrap-admin.sh` with the same `AGNES_VERIFY_PORT`. A request
without a token is a 401 in this mode, so plain `curl` no longer works; send
`-H @<header file>` built from a token file rather than putting a token on the
command line.

Personas: `.claude/skills/verify-agnes-app/scripts/persona.sh <email> [<label>
[<token request JSON>]]` creates the user through the product's own path
(`POST /api/users` with an invite as the admin, `POST /auth/password/setup`
with a generated password, then `POST /auth/tokens` from that session) and
writes the PAT to `state/personas/<email>/<label>.token` and the password to
`state/personas/<email>/password` (the email lower-cased). If the setup call
fails, the invite is kept in `setup.json` there and a rerun retries it; an
invite that setup rejects with 400 (expired after seven days, or used) cannot be
retried, so pick another email. A second call for the same email signs in
with that password and mints another PAT, so
`persona.sh analyst@verify.localhost stack '{"surface":"stack"}'` adds a
narrowed token; the admin's own narrowed token is `persona.sh
admin@verify.localhost stack '{"surface":"stack"}'`. New users get the
`Everyone` group only; grant more through the admin API with `state/cli.token`.
In the browser, sign in on `/login` with the persona's email and the password
from its file. `persona.sh` refuses to run in dev mode.

Ready means usable, not just listening: poll `GET /api/health` until it
answers (about 6-10 s on a warm venv), then run Doctor. A schema that is not
at head means migrations failed; read `state/migrate.log`.

Prerequisites: the worktree's `.venv` (in a fresh worktree `launch.sh` creates
it with `scripts/dev/worktree-link-shared.sh`), `postgresql@18` from
Homebrew on `PATH`, `pnpm` (corepack). Docker is not used: Docker Desktop is
quit externally on some laptops and the compose stack is slower to iterate on.

## Doctor

`.claude/skills/verify-agnes-app/scripts/doctor.sh` — read-only. It passes
only when the launched PID is alive and is the process listening on the port,
`/api/health` is `ok` with the Postgres schema at head, and `/api/me/profile`
answers as `dev@localhost`. In real-auth mode it instead requires a 401
without a token and `admin@verify.localhost` with `state/cli.token`, and fails
until the admin bootstrap has finished. Example: `doctor: OK schema
0330_pa_notices, user dev@localhost, auth dev, version dev`. Run it before the first drive, after anything
surprising, and after any failed drive. A FAIL line names the broken piece.

## Drive

Three surfaces, all against `http://127.0.0.1:9100`:

- **Browser** — the desktop app's Browser pane (`mcp__Claude_Browser__*`):
  `navigate` with the `tabId` from `preview_start`, `find` and `read_page` to
  locate elements by role and accessible name (`link "Verify probe"`,
  `button "Actions for Verify probe"`), `computer` `left_click` with the
  returned `ref`. Prefer `get_page_text`/`read_page` over screenshots for
  reading; `find` right after `navigate` can race the React render — wait a
  second or retry once. No pixel coordinates, no CSS classes.
- **CLI** — `.claude/skills/verify-agnes-app/scripts/cli.sh <agnes args>`
  runs this worktree's CLI (`python -m cli.main`, not the installed `agnes`)
  with an isolated `HOME`, `AGNES_SERVER` set, and a PAT minted once per run
  for `dev@localhost` (in real-auth mode, the bootstrapped admin's PAT), after Doctor passes (it refuses to talk to anything
  Doctor does not recognise as this run's instance). It `cd`s into the CLI home, so pass absolute file
  paths. Commands that demand an interactive session (for example `agent
  create`) refuse the PAT with `interactive_session_required` — use the web
  page or the REST call the feature file names.
- **REST** — plain `curl` with no credentials is the dev session; in
  real-auth mode send a persona's or the admin's PAT.

Grants and seed data are per feature: each feature file lists its
preconditions and how to create them through the product's own API.

## Measure page quality

For a change to a page, the shell or the bundle, run the page-quality probe
against the instance you launched. It opens ten key pages (Home, Chat, Chats,
Library, Library `?scope=available`, Agents, Artifacts, Inbox, Admin People,
Settings) at 1440, 768 and 375 px, three loads per cell, in headless system
Chrome through Playwright (`--browser-channel chromium` for the bundled one):

```bash
PORT=$(.claude/skills/verify-agnes-app/scripts/port.sh)
.venv/bin/python scripts/dev/ui_probe.py --base-url "http://127.0.0.1:$PORT" \
  --out-dir "${TMPDIR:-/tmp}/agnes-verify-$PORT/evidence/ui-probe"
```

`port.sh` prints the port of the run (set `AGNES_VERIFY_PORT` the same way as
for the launch; `9100` by default). It takes
about 2.5 minutes for the 30 cells; `--pages home,library --widths 768
--runs 1` is the quick check for one fix. It is report only: the exit code is
0 whenever it ran, and 2 only when it cannot run: the instance or the
browser is unavailable, or the `--storage-state` file does not exist. A page
that lands on `/login` or answers 400 or higher is a failed load. A cell whose
loads all fail is an ERROR cell, not a pass; a cell with some failed loads is
scored from the successful ones and carries an `n/m loads` note.

It writes `ui-probe-<commit>.json` and `.md` into `--out-dir`, both stamped
with the commit of the checkout that ran it and the instance's `/api/version`.
Per cell, the medians of: CLS (largest 1 s session window, with the elements
that shifted), horizontal overflow, extra skeletons (loading placeholders
that replace one another, `[data-skeleton]` and `[data-page-skeleton]`), JS
bytes on a cold first visit (transferred and decoded), TTFB, LCP, settle (the
last request or DOM change, once 500 ms stay quiet), time spent waiting on
`/api/` calls, React commits, and TBT from one extra load at 4x CPU slowdown.
A cell is within budget when its median CLS is at most 0.1 and its overflow
at most 2 px; the report opens with the cells within budget out of all cells,
with how many were measured, errored or partial. Two runs compare only cell
by cell: the same page and width must be measured in both, with the same loads.

Compare a change by running the probe on the base commit and on yours with
the same flags and reading the two Markdown tables side by side; one load of
one page is noise, the median of three is the unit. `--storage-state` takes a
Playwright session file for an instance without `LOCAL_DEV_MODE`.

Without Homebrew, `launch.sh` needs `initdb` and `node` on `PATH`: the
`pixeltable_pgserver/pginstall/bin` directory and `playwright/driver/node`
inside the worktree's `.venv` provide both.

## Evidence

Put every proof under `<run dir>/evidence/<feature-id>/`; cleanup never
touches it. For each verified behavior keep:

- the user action: the exact command with stdout/stderr and exit code, or the
  browser steps;
- the resulting state from a second, read-only view: a list or detail page
  (`get_page_text` or the `find` result for the element, plus a screenshot —
  copy the image path the screenshot tool reports into the evidence dir), or a
  read-back over CLI/REST;
- the side effect where there is one: the stored row, the blob written under
  `state/artifacts/`, the audit or history entry.

Rules: drive the real user path, not internal setters, test-only endpoints or
direct database writes; a success message alone is not proof — reopen or
re-list; the only acceptable stand-ins are the ones a production boundary
already isolates (no LLM key, so a chat turn cannot be answered).
When a journey cannot be completed, report it as failed with the reason, and
record the reason in that feature's `Gotchas`. Never weaken the journey to
make it pass, and never report a path you skipped as verified through another.

## Cleanup

1. Stop the server you started: `preview_stop` with its `serverId`, or kill
   the background launch.
2. `.claude/skills/verify-agnes-app/scripts/cleanup.sh` — kills the PID in
   `uvicorn.pid` only if it is still this uvicorn listening on the run's port, stops the run's Postgres
   cluster, deletes `state/`, and lists the evidence it kept.
3. Confirm: `lsof -nP -iTCP:9100 -iTCP:55100 -sTCP:LISTEN` prints nothing and
   the evidence is still listed.

Never kill by process name; other worktrees run uvicorn too. Run cleanup after
every failed attempt of your own as well, so a broken run does not strand
Postgres on its port. After an "in use by another launch" refusal there is
nothing to clean: cleanup refuses a run dir another checkout launched or a
launch still holds. The web bundle built under `app/web/static/spa/` is gitignored and stays.

## Keeping the map honest

When a change alters a mapped feature's user path, update its file in the same
PR. The periodic audit is the explicit-only
[`maintain-verify-agnes-app`](../maintain-verify-agnes-app/SKILL.md) skill
(a port of the pstack `maintain-verification-skill` loop): read each feature
from source, drive every feature live once, and ship only proven corrections
to this directory. Adapted from the MIT-licensed
`create-verification-skill` in `cursor/plugins` (`pstack`).
