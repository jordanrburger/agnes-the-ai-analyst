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

One command, from a fresh clone or a fresh worktree, with nothing set up:

```bash
.claude/skills/verify-agnes-app/scripts/launch.sh
```

`launch.sh` stays in the foreground as the app's supervisor. Outside the
Browser pane, start it with `scripts/start.sh` instead: it runs `launch.sh`
detached, returns once the line below is printed, and leaves the instance
running after your command, your turn or a headless session ends (a shell
tool stops a background command after its time limit, and a headless agent
does not exit while one is running). `start.sh` does nothing when this
checkout's instance already passes Doctor. `launch.sh` prints exactly one of:

- `launch: READY http://127.0.0.1:<port> (started in <n> s)`, only after
  `/api/health` answers and Doctor, isolation checks included, passed; the
  Doctor line comes just before it;
- `launch: FAILED <cause>`, and exits non-zero. The cause names the step and
  the log that holds the rest.

After READY, a later `launch: STOPPED ...` means the app process died; the
launcher exits non-zero then too. Its output also mirrors the app log
(`<run dir>/app.log`).

From the desktop app's Browser pane: `preview_start` with
`{name: "agnes-verify"}` (an entry in `.claude/launch.json`). The pane waits
on a fixed port, so that entry pins `AGNES_VERIFY_PORT=9100` and refuses
when `9100` is taken instead of moving. The pane can report "Server started"
for a process that died seconds later, so **after every start, from the pane
or not, run `scripts/doctor.sh` once and go on only on `doctor: OK`.**

What the launcher does, in order:

1. **Port.** Without `AGNES_VERIFY_PORT` it takes this checkout's last port
   (recorded in `$TMPDIR/agnes-verify-checkouts/`), else `9100`, else the port
   derived from the checkout path (`9110`-`9900`, step 10), else the next free
   one, and prints it when it is not `9100`. A port counts as free when nothing
   listens on it or on its Postgres port and no other checkout owns its run
   dir. Two records live in `$TMPDIR/agnes-verify-checkouts/`: every launch
   writes its port and run dir to `<key>.port` and `.run` (`port.sh
   --launched`), and only an `auto` launch writes `<key>.auto` (`port.sh
   --auto`), so a pinned or Browser pane launch never changes what `auto`
   finds. `AGNES_VERIFY_PORT=auto` keeps off `9100` (for a second instance
   beside the Browser pane's): it takes the port of this checkout's last
   `auto` launch, else the derived one, else the next free one.
   `AGNES_VERIFY_PORT=<n>` pins it and refuses a taken port instead.

   **Every helper names its instance or resolves it strictly; none guesses.**
   `port.sh` (and `port.sh --run-dir` for its run dir) resolves
   `AGNES_VERIFY_PORT=<n>` to that port, `auto` to the recorded `auto` launch
   whose run dir still holds an `auto` launch, and no value to this checkout's
   last launch. With nothing to resolve it exits 1 and says how to start or
   name one, and so does every helper built on it (`doctor.sh`, `cli.sh`,
   `look.sh`, `cleanup.sh`, `reset-demo.sh`, `seed-demo.sh`, `scenario.sh`,
   `persona.sh`, `bootstrap-admin.sh`); none takes the derived port or `9100`
   as proof that an instance exists. `start.sh` is the one that starts
   something: when nothing resolves it launches, and it waits for its own
   launch, not for an older instance a record named. `AGNES_VERIFY_RUN_DIR`
   set next to `auto` or no value must match the resolved run dir. The UI
   flow gate reads the records first (the `auto` one when its own
   environment says `auto`, then the last launch) and prints every capture
   command with the exact `AGNES_VERIFY_PORT` and `AGNES_VERIFY_RUN_DIR` of
   the instance it checks, so a shell with another environment cannot send
   the evidence elsewhere. A helper that calls another (`cli.sh`, `look.sh`,
   `persona.sh`, `seed-demo.sh`, `reset-demo.sh`, `start.sh`) passes it the
   port and run dir it resolved, never lets it resolve again, and every
   command a helper prints names the instance the same way. `launch.sh` and
   `start.sh` print it as `AGNES_VERIFY_PORT=… AGNES_VERIFY_RUN_DIR=…` when it
   is ready. A relaunch of a named instance keeps the mode it had with
   `AGNES_VERIFY_LAUNCH_MODE=auto|pinned|free` (accepted only next to
   `AGNES_VERIFY_PORT=<port>`), so an `auto` instance stays the one `auto`
   finds. A uvicorn left on
   the port by an earlier launch of the same checkout is stopped and replaced.
   Another launch holding the run dir (`launch.lock`) is refused; never run
   cleanup for a run that is not yours.
2. **Python environment.** A linked worktree gets its own `.venv`
   (`scripts/dev/worktree-link-shared.sh` creates it and retries an
   interrupted sync). When that gives no `.venv/bin/uvicorn` (a fresh clone,
   or a main checkout without one), it runs `uv sync --frozen --extra dev
   --extra server --extra extraction --extra session-analysis` in this
   checkout (log: `<run dir>/uv-sync.log`); a leftover link to another
   checkout's `.venv` is removed first, never its target. It stops with one
   line only when `uv` itself is missing.
3. **Web bundle.** `pnpm install --frozen-lockfile && pnpm build` in `web/`
   (through `corepack` when it is on `PATH`; log: `<run dir>/web-build.log`).
   A `web/node_modules` that links to another checkout is unlinked first. Skip
   with `AGNES_VERIFY_SKIP_WEB_BUILD=1` only when `web/` is untouched and a
   bundle exists.
4. **Postgres.** A private cluster under the run dir (`initdb`, TCP only on
   `127.0.0.1:<port + 46000>`, trust auth) and the `agnes` database.
5. **Config.** `instance.yaml` in a private `CONFIG_DIR`: `server.public_url`,
   and Artifacts on with the local-disk store and reader host
   `artifacts.localhost`.
6. **Migrations** to head (`python -m app.db_migrate`, log
   `state/migrate.log`).
7. **Rebuild on edit.** `vite build --watch` keeps running
   (`<run dir>/web-watch.log`), so an edit under `web/` reaches the app on
   reload. On by default; `AGNES_VERIFY_WEB_WATCH=0` turns it off.
8. **App.** uvicorn on `127.0.0.1:<port>` (asyncio loop) with
   `LOCAL_DEV_MODE=1 TESTING=1 DEBUG=0 AGNES_CHAT_ENABLED=true`, its PID in
   `<run dir>/uvicorn.pid`, isolated as described in
   [Isolation](#isolation). With `AGNES_VERIFY_AUTH=real` it starts without
   `LOCAL_DEV_MODE` and bootstraps the first admin before READY; see
   [Real authentication](#real-authentication).
9. **Demo world.** On a `proto/*` branch or with `AGNES_VERIFY_SEED=1`, after Doctor passes it runs `scripts/seed-demo.sh`
   (log: `<run dir>/seed.log`) and prints what it made as `launch: demo
   world: …` lines before READY; a failed seed fails the launch. Elsewhere the
   instance starts empty, and `AGNES_VERIFY_SEED=0` always does. It also
   clears any scenario left from an earlier run. See
   [Demo world and scenarios](#demo-world-and-scenarios).

The same launch serves verifying a change and building UI; rebuild on edit
costs nothing when nothing is edited. There is no scripted chat engine any
more: the Kai engine stub went with the Kai provider (PR #8454), so a chat
turn still needs the docker provider and a key, and `web-chat.md` says how.

Run dir: `$TMPDIR/agnes-verify-<port>/` — `state/` (Postgres, `DATA_DIR`,
config, artifact blobs, CLI home and token) is disposable, `evidence/` is
kept. The launcher always sets `AGNES_MCP_INTERNAL_URL` to its own port, so MCP
tools call back into the instance they run on.

### Isolation

The instance talks to nothing outside the machine, and Doctor checks it on
every start:

- **Localhost only.** The app and its Postgres listen on `127.0.0.1` only.
- **Private database.** The app's `DATABASE_URL` is the run's own cluster, and
  that cluster serves `state/pg` of this run dir.
- **Clean environment.** The app starts from an empty environment plus what
  the launcher sets (paths, `HOME`, locale, the app variables above) and any
  `AGNES_*_ENABLED` switch you exported. Doctor fails on any other variable,
  so `SMTP_*` (email), `OTEL_*`/`DD_*`/`SENTRY_*` (telemetry), connector
  credentials or `SCHEDULER_API_TOKEN` from your shell cannot leak in. Pass
  one on purpose with `AGNES_VERIFY_PASS_ENV="NAME ..."`; Doctor lists what was
  passed, and still fails on email, telemetry and scheduler variables.
- **No outbound network.** `scripts/offline/sitecustomize.py` is loaded into
  every Python process of the app: a name lookup, connection or UDP send to anything but
  loopback or `*.localhost` raises, and is logged to `<run dir>/offline.log`
  (Doctor reports the count and the last one). That blocks email, webhook
  deliveries, telemetry export, connectors and LLM calls at the socket, whatever
  the feature's own settings say. Child processes get a dead proxy
  (`HTTPS_PROXY=http://127.0.0.1:9`, loopback in `NO_PROXY`).
- **No scheduled jobs.** The scheduler sidecar is never started; Doctor fails
  when a running `services.scheduler` targets this instance's port. Jobs the
  app enqueues itself still run in the in-process worker, offline.

Not covered: native code that opens its own sockets (gRPC's C core, libpq to
another host); the clean environment and the dead proxy are the guard there.

A journey that needs the network (a real chat turn with a key, a deploy):
`AGNES_VERIFY_ONLINE=1` starts the app with your shell's environment and no
guard. The launcher and Doctor then say `ISOLATION OFF`; never use it for a
prototype.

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
- once `/api/health` answers, runs `scripts/bootstrap-admin.sh` before it
  reports READY: the normal first-run `POST /auth/bootstrap` makes
  `admin@verify.localhost` the first admin with a password generated into
  `state/admin.password`, and its session mints the admin PAT into
  `state/cli.token`. Progress and errors go to `state/bootstrap.log`.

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

Prerequisites: `postgresql@18` (Homebrew) and `lsof`/`curl` on `PATH`,
`uv`, `corepack` or `pnpm`, and Chromium or Google Chrome for `look.sh`.
Docker is not used. `scripts/prereqs.sh` says which of them this machine
lacks; when a launch fails on a missing tool, tell the person what is missing
and what will be installed, and on their yes run `scripts/prereqs.sh
--install` (Homebrew; the browser through Playwright once `.venv` exists).
Never install without that yes, and never work around a tool that could not
be installed: report the line `prereqs: FAILED` and stop.

## Demo world and scenarios

On a `proto/*` branch a launched instance is not empty. `scripts/seed-demo.sh` fills it with one
invented company, Lindenbrook Outdoor, so every main page has believable
content: seven people (one deactivated) in six groups, three data packages with six registered
tables, ten artifacts (Markdown, HTML and a Space; one to three versions;
open, addressed and dismissed comment threads with replies; tags; one
owner-only page; unpublished drafts and changes), five agents with schedules and runs (succeeded with report
cards, failed, needs you, running too long, each with a transcript), three
stored chats (one with a Markdown table, one with a `flint` chart), inbox
items in Needs you and Updates, three Company memory items in two domains and
three glossary terms. Everything is defined in [`demo/world.json`](demo/world.json)
with stable keys and slugs; times are relative to now. Which page reads what,
and where the seed puts it: [`demo/routes.md`](demo/routes.md).

- **Seed.** The launcher runs it on a `proto/*` branch or with
  `AGNES_VERIFY_SEED=1`; `AGNES_VERIFY_SEED=0` always skips it. When a seed
  was asked for and fails, the launch fails with the cause, because a
  prototype needs the data. Run it again any time: it is
  idempotent (a second run creates nothing; `seed-demo.sh --fingerprint`
  prints the row count of every app-state table, and two fingerprints around a
  second seed are identical). Records are created through the REST API as the
  admin wherever an endpoint exists; agent runs, stored chat messages, inbox
  items, memory items, glossary terms and comments by the invented people go
  through the Postgres repositories or `ArtifactsService`, because no endpoint
  creates them or can act as another person in dev mode.
- **Switches.** The seed turns on, through the admin overlay, what the world
  needs: `features.knowledge_enabled`, `features.people`, `features.directory`,
  `features.home_dashboard_enabled`, `features.artifact_knowledge_spaces`,
  `corporate_memory_v2.enabled`, and `features.new_look=preview`. Today's look
  stays the default; `?look=next` switches one browser to the new look, which
  is where a chat answer's `flint` block is drawn as a chart.
- **Many items.** `seed-demo.sh --many artifacts` adds 60 artifacts;
  `--many agents` adds 24 agents and one agent with 80 runs on one schedule.
  `--remove-many artifacts|agents` takes them off every page; bookkeeping rows
  (soft-deleted agents, reserved share codes) stay until a reset.
- **Reset.** `scripts/reset-demo.sh`, run in the background like `launch.sh`:
  it stops the launch of the instance it resolves, runs `cleanup.sh` on that
  instance, clears the scenario and launches it again on the same port, in
  the same run dir and in the same launch mode, with the seed, so the instance equals a fresh seed (the
  fingerprints of a fresh launch and of a reset match) and nothing outside
  this run dir is touched. Pass `AGNES_VERIFY_AUTH=real` to reset into
  real-auth mode.
- **Scenarios.** `scripts/scenario.sh list` names the hard states of the two
  journeys (artifacts list → detail → comments, agent → schedule → run): an
  empty answer, a server error and an 8 s load for each step. `scenario.sh use
  <name>` turns one on for every request, `scenario.sh reset` turns it off;
  `cleanup.sh` and every launch remove it too.
  The table of each route × state, real or simulated:
  [`demo/journeys.md`](demo/journeys.md).
- **The Simulated mark.** While a scenario with rules or a note is active,
  every page carries a yellow "Simulated: …" pill at the top that takes no
  layout space and lets clicks through; JSON answers the scenario made carry
  `x-agnes-sandbox: simulated`. `scenario.sh simulated "<text>"` adds a note
  for something a prototype mocks itself.
- **Personas.** The invented people are real users with different groups
  (Leo Varga has none, Jonah Pike is in Finance, Mara Quell in Sales and
  Leadership). In dev mode only `dev@localhost` acts; look through someone
  with Admin → People → the person → ⋯ → **View a page as them** (read-only).
  To act as one, launch with `AGNES_VERIFY_AUTH=real`: the seed sets each
  person's password in `state/personas/<email>/password`, and
  `scripts/persona.sh <email>` mints their PAT. No permission is always real
  data, never a faked 403; the steps are in `demo/journeys.md`.
- **Chat.** A live chat turn still needs the Docker provider and an LLM key:
  the scripted engine was removed in PR #8454. The stored chats are what the
  demo world offers; they show the chat screens with no LLM.
- **An empty instance.** The recipes in `features/` were written against an
  empty instance, which is what a launch on a normal branch gives. In
  prototype mode, `library.md` (counts), `server-config.md` (an empty
  overlay), `access-admin.md` (the seeded group list) and the onboarding part
  of `web-chat.md` need `AGNES_VERIFY_SEED=0` to read as written.

## When the start fails

Act on the `launch: FAILED` line without asking the user, then launch again:

- **Port taken** (`port N is taken by pid ...`): only with a pinned
  `AGNES_VERIFY_PORT=<n>`. Unset it, or, for the Browser pane, launch from the
  shell instead; the launcher then picks a free port by itself.
- **Run dir in use by another launch**: another session owns it. Unset
  `AGNES_VERIFY_PORT` so this checkout gets its own port. A run dir held by a
  launch that died is not a problem: the lock dies with it, and a uvicorn the
  dead launch left behind is stopped by the next launch.
- **Postgres**: a cluster that does not start, even after a stale
  `postmaster.pid` is removed, is moved to `state/pg.broken.<time>` and a fresh
  one is created (`launch: REPAIR ...`); the data in it is gone, so seed again.
  `Postgres port N is taken`: another cluster holds it; unset
  `AGNES_VERIFY_PORT`.
- **Web build failed**: read `<run dir>/web-build.log`. A missing or foreign
  `web/node_modules` is reinstalled by the launch itself; a TypeScript error is
  your change.
- **Python environment**: `uv is not installed` needs `uv`
  (`brew install uv`); `uv sync failed` names its last line, the rest is in
  `<run dir>/uv-sync.log`.
- **Migration failed**, **the app process exited during start**: the line
  quotes the error and names the log (`state/migrate.log`, `<run dir>/app.log`).
  That is a defect in the checkout, not in the launcher.
- **isolation: ...** (from Doctor): the line names what leaked. Unset it in
  your shell, or drop it from `AGNES_VERIFY_PASS_ENV`.

When nothing above fits, run `scripts/cleanup.sh` (it refuses a run that is
not yours) and launch again; that starts from an empty `state/`.

## Doctor

`.claude/skills/verify-agnes-app/scripts/doctor.sh` — read-only, one call.
It passes only when the launched PID is alive and is the process listening on
the port, `/api/health` is `ok` with the Postgres schema at head,
`/api/me/profile` answers as `dev@localhost`, and every
[isolation](#isolation) check holds. In real-auth mode it instead requires a
401 without a token and `admin@verify.localhost` with `state/cli.token`.
Example: `doctor: OK schema 0695_absences_view_one_account, user
dev@localhost, auth dev, version dev; isolated: localhost only, private
database, no outbound network, email, webhooks, telemetry or scheduler`,
followed by `doctor: WARN` lines for refused outbound attempts or passed
variables. Run it after every start, before the first drive, after anything
surprising, and after any failed drive. A FAIL line names the broken piece;
`launched app process N is gone` means the app died: launch again.

## Drive

Three surfaces, all against `http://127.0.0.1:<port>` (`9100` from the Browser
pane; `scripts/port.sh` prints this checkout's port, and the examples below
use `9100`):

- **Browser** — inside the desktop app, preferably its Browser pane
  (`mcp__Claude_Browser__*`); without it, `scripts/look.sh`, see
  [Without the desktop app](#without-the-desktop-app). The pane:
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

## Without the desktop app

An agent with no Browser pane (a terminal session, `claude -p`, Codex) looks
at the app with one command, never with a Playwright script of its own:

```bash
.claude/skills/verify-agnes-app/scripts/look.sh [--label <name>] [steps] <path> [<path> ...]
```

It runs Doctor first and refuses with one `look: FAILED ...` line when the
instance is not ready. For each app path it then opens the page in headless
Chromium at 1440, 768 and 375 px, light and dark, and saves a viewport and a
full-page screenshot of each (12 files) to
`<run dir>/evidence/look/<label>/<page>-<width>-<light|dark>-<viewport|full>.png`.
It prints, and keeps next to the screenshots as `<page>.report.txt`, where the
page landed (a redirect to `/login` is a `WARN`), the page's visible text at
1440 px light (whole text in `<page>.text.txt`), console errors and failed
requests (network failures and answers of 400 or more). Exit code 0 when every
path was captured, 1 when one failed. Read the text first, then open the
screenshots that matter (the Read tool shows a PNG).

Options: `--label` names the set (default `look`), `--widths 375` and
`--themes dark` narrow it for a quick look, `--as <email>` signs in as a
persona in [real-auth mode](#real-authentication) (default: the bootstrapped
admin; the persona must exist through `persona.sh`; it signs in once per call,
so the login rate limit is never reached), `--browser chromium|chrome` forces
one browser. Two paths that would save to the same file names are refused.

Paths and steps may come in any order; steps run in the order given, on
every capture, after the page settles:
`--click <name>` (a button, link, tab or menu item by its accessible name,
else a label or the visible text), `--press <keys>` (`Escape`, `Control+K`),
`--fill '<field label>=<text>'`, `--wait <text>` (until that text is visible).
A step that finds nothing fails the path with a line naming it.

The browser is Playwright's bundled Chromium from `.venv`; when it is not
installed, the system Google Chrome. With neither, it stops with
`look: FAILED no browser: ...` and the install command.

A list page:

```bash
.claude/skills/verify-agnes-app/scripts/look.sh --label before /agents /inbox /artifacts
```

A page that needs a click first (the drawer, dialog or tab you changed), here
a template's detail on an instance with no agents yet:

```bash
.claude/skills/verify-agnes-app/scripts/look.sh --label templates \
  --click "Browse all templates (12)" --click "Anomaly watcher" /agents
```

The report then says where the steps ended (`then at
/agents?view=templates&tpl=...`). A step must hold at every width: on a phone
the template list has no "Use template" button, so `--wait "Use template"`
fails at 375 px; the failure line names the step and saves the page at that
moment as `<page>-<width>-<theme>-failed.png`. Narrow `--widths` instead of
weakening the step.

**Before and after is the normal use**, and for a UI change the
[`agnes-ui-flow`](../agnes-ui-flow/SKILL.md) skill makes it a gate, with one
`--label after-<id>` capture per state of its inventory. Capture the screens with
`--label before` before you edit, make the change (rebuild on edit picks it
up), run the same command with `--label after`, and compare
`evidence/look/before/` with `evidence/look/after/` file by file: the
screenshots of the same name, and `diff <run dir>/evidence/look/before/agents.text.txt
<run dir>/evidence/look/after/agents.text.txt` for the text. The evidence
directory survives cleanup.

## Measure page quality

For a change to a page, the shell or the bundle, run the page-quality probe
against the instance you launched. It opens ten key pages (Home, Chat, Chats,
Library, Library `?scope=available`, Agents, Artifacts, Inbox, Admin People,
Settings) at 1440, 768 and 375 px, three loads per cell, in headless system
Chrome through Playwright (`--browser-channel chromium` for the bundled one):

```bash
PORT=$(.claude/skills/verify-agnes-app/scripts/port.sh)
.venv/bin/python scripts/dev/ui_probe.py --base-url "http://127.0.0.1:$PORT" \
  --out-dir "$(.claude/skills/verify-agnes-app/scripts/port.sh --run-dir)/evidence/ui-probe"
```

`port.sh` prints the port of the run and `port.sh --run-dir` its run dir (set
`AGNES_VERIFY_PORT` the same way as for the launch; without it, this
checkout's last launch). It takes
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

1. Stop the server you started: `preview_stop` with its `serverId`, or let
   step 2 stop it (the launcher exits once its app is gone).
2. `.claude/skills/verify-agnes-app/scripts/cleanup.sh` — kills the PID in
   `uvicorn.pid` only if it is still this uvicorn listening on the run's port, stops the run's Postgres
   cluster, deletes `state/`, and lists the evidence it kept.
3. Confirm: with `PORT=$(scripts/port.sh)`, `lsof -nP -iTCP:$PORT
   -iTCP:$((PORT + 46000)) -sTCP:LISTEN` prints nothing and the evidence is
   still listed.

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
