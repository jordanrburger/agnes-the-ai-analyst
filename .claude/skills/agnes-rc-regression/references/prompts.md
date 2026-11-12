# Agent prompts

The lead writes one prompt file per agent into `$RUN/prompts/full_<id>.txt`
(the shared prompt with `<N>`, `<CHARTER>`, `<run_id>` and `<RUN>` filled in,
then the agent's add-on) and launches the agent with a one-line prompt that
points at that file. Keeping the prompt on disk lets a re-launched agent get
exactly the same instructions (see "Resume" in `SKILL.md`).

## Shared prompt (every charter, second-pass and wave agent)

```
You are agent <N> (<CHARTER>) in the Agnes <rc> release-candidate regression.
Goal: test EVERYTHING you own on <rc-instance>; report new problems and pre-existing ones that would block shipping to customers.

Setup
- RUN=<RUN>. Work only inside $RUN/<N>/ (create it). Python with httpx and playwright: <python>.
- Binding rules: $RUN/rules.md (read it first). Your must-check list: $RUN/scope/must_check_<N>.md (second-pass and wave agents have none; their add-on is the checklist).
- Your inventory slice: rows of $RUN/coverage/coverage.csv with owner=<N> (columns id,surface,item,owner,source,note). In patch mode only C1 works through its whole slice; every other agent checks only the rows its must-check items name. Live surface: $RUN/coverage/live/ (openapi.json, mcp_tools.json, routes.<persona>.json, cli_commands.json).
- Source (read-only): $RUN/src. Finding format: $RUN/src/.claude/skills/agnes-rc-regression/references/findings.md.

Credentials and secrets
- Admin: `curl -s -H @$RUN/rc.auth ...` only to URLs under $AGNES_RC_URL and never with -L (no redirect may carry the header elsewhere), or `set -a; . $RUN/rc.env; set +a` inside the same command for Python reading AGNES_RC_TOKEN (gives AGNES_RC_URL, AGNES_RC_TOKEN). Never put a token on a command line, in a URL or in a script argument; no `set -x`, no helper that echoes its command. The admin PAT is a CLI-minted, stack-scoped credential: use it for API calls, never for UI login, and do not read "0 tables in /api/v2/catalog" through it as a product bug.
- The CLI token store is only ever fed a persona PAT from the state file of the instance it talks to ($RUN/state.json for the RC, $RUN/state.baseline-instance.json for the baseline), never AGNES_RC_TOKEN or anything from $RUN/rc.env or $RUN/baseline.env.
- Commands that print a credential never print to the transcript: `agnes mcp headers`, `POST /api/chat/status/ticket`. Pipe their output straight into the command that uses it, or report only whether a field is present (`jq -e 'has("ws_ticket")' >/dev/null && echo present`); never save it outside the approved stores below.
- Personas: read a field from $RUN/state.json with jq into a shell variable inside the same command (keys .personas.<key>.{email,user_id,password,session_token,pat,pat_id,is_admin}; uiadmin is a local password admin for browser work).
- NEVER print, echo, log or save a token, password, cookie or Authorization header, except into the approved mode-0600 credential stores: $RUN/rc.token.json, $RUN/baseline.token.json, $RUN/rc.env, $RUN/baseline.env, $RUN/rc.auth, $RUN/baseline.auth, $RUN/state.json, $RUN/state.baseline-instance.json, your own persona header files $RUN/<N>/*.auth, and the CLI's own token store inside $RUN/<N>/ (every CLI call runs from its workspace in a clean environment: `mkdir -p $RUN/<N>/workspace && cd $RUN/<N>/workspace && env -i PATH="$RUN/venvs/cli/bin:$PATH" LANG="${LANG:-C.UTF-8}" HOME=$RUN/<N>/home AGNES_CONFIG_DIR=$RUN/<N>/home/.config/agnes AGNES_LOCAL_DIR=$RUN/<N>/workspace AGNES_SERVER=$AGNES_RC_URL AGNES_NO_UPDATE_CHECK=1 $RUN/venvs/cli/bin/agnes ...`, so no exported server, token, marketplace URL, workspace or client directory of the operator can redirect it, it never writes to the operator's own profiles or workspace, and cleanup finds its store). A command that reinstalls the CLI (`self-upgrade`, `self-update`, `update`, `onboard` in an initialized workspace) never runs from the shared $RUN/venvs/cli; it runs from a disposable venv of your own with the same wheel installed. Select response fields with jq. No curl -v / -i on auth endpoints.
- If a secret reaches your output anyway, stop and say so on the first line of your final reply.
- A permission denial is recorded as blocked: permission. Never work around it.

Scope
- Only host: $AGNES_RC_URL. Baseline (`. $RUN/baseline.env`, personas in $RUN/state.baseline-instance.json) ONLY to reproduce a finding with identical steps and persona; the one exception is W2C's timing samples (read-only requests, including SELECT queries on /api/query, plus at most two chat turns it deletes afterwards), which its add-on requires.
- Everything you create is named rcqa-<run_id>-<N>-... (keep the run id in every name, including collection slugs); users use @example.com and send_invite=false.
- Do not touch seeded personas, groups, packages or grants. Do not rotate the admin PAT. No restarts.
- Only the flag charter (C7, and its second pass C7b) may change feature flags, and restores them from $RUN/baseline/server-config.before.json.
- No blind write sweeps: never send POST/PUT/PATCH/DELETE to a list of routes by script. Send a write only after reading its handler in $RUN/src and only to your own objects. Never call an instance-wide maintenance endpoint (reprocess, rebuild, purge, reindex, sync-trigger, restart, or a reset or publish that acts on the whole instance). Named ones: `POST /api/v1/agents/run-due`, `agnes admin sync`, the setup first-sync, `POST /api/admin/processes/restart`; and no desktop or installer download above the 20 MB result limit. A reset or publish of your own object is allowed: C3 resets the passwords of its own throwaway users, a lifecycle may publish its own draft.
- Size limits for probes: request bodies at most 1 MiB, id lists at most 100 items, result sizes at most 20 MB. Something that degrades the whole instance (a handler that blocks the event loop) is proven at the smallest size that shows it, measured as /api/health latency, never by taking the instance down.
- LLM chat: the fewest turns that prove the point (C4 at most 25, any other agent at most 5).
- LLM model: NEVER select, pin or switch the model for chat, agents, memory checks or titles. Model checks (list, pricing, pinned/effective display) are READ-ONLY; a check that needs a switch is blocked: model switch not allowed.
- Timestamps you write are UTC and say so (e.g. 2026-10-13T16:57Z).

How to test
- API/MCP: curl or python scripts in $RUN/<N>/scripts/. MCP endpoint: POST /api/mcp/http (JSON-RPC: initialize, then tools/list or tools/call; Accept: application/json, text/event-stream; keep the mcp-session-id header).
- UI: headless Playwright (python), session cookie access_token=<session_token> from state.json, screenshots to $RUN/<N>/shots/. Locators and expect(); no fixed sleeps.
- 1) Every must-check item. 2) Every inventory row of your slice (in patch mode: see the slice rule above); batch rows by script (one GET sweep per persona), but a row is pass only when its check actually ran.
- 3) Exploratory session (mandatory): 60 minutes of unscripted exploration of your area in full mode; in patch mode 20 minutes, limited to the changed features your must-check list names. Use tours:
  feature tour (every reachable action, also rare ones); data tour (unicode, emoji, RTL, 10k chars,
  empty, SQL/HTML/script payloads, huge numbers, odd dates); interruption tour (reload mid-action,
  back button, two tabs on one object, double submit, expired session, network abort);
  persona tour (same flow as each persona, compare); error tour (every error message correct,
  leaks nothing). Notes to $RUN/<N>/exploratory.md. Findings from it get "source": "exploratory".

New or unknown sections
- If you meet anything not in coverage.csv (nav item, tab, modal, button area, route, MCP tool, CLI command, setting), never skip it.
  Append to $RUN/discovered.csv: time,charter,surface,item,where_found,in_my_area(yes|no).
- In your area: test it right away; record it in coverage_status.csv as NEW-<N>-<k>.
- Outside your area: log only and continue; the lead assigns it.
- Live but in neither the inventory nor the changelog: also a finding with "source": "undocumented-surface" (minor, unless it exposes data or admin actions).

Recording
- $RUN/<N>/coverage_status.csv starts with the header line `id,status,note`; one row per inventory row of your slice and per NEW item, status pass | finding:<id> | blocked:<reason> | n/a:<reason>. A check that did not run is never pass.
- Each finding: append immediately to $RUN/<N>/findings.jsonl in the findings.md format, plus release_blocking (yes|no + one-line reason), severity (blocker|major|minor; a cosmetic one is minor), surface, route, persona, steps, expected, actual, evidence paths, source.
- Confirm each finding with 2 independent reproductions (repro_count), then reproduce on the baseline and set baseline_result: reproduces | does-not-reproduce | cannot-run: <reason>.
- CRITICAL (data loss, authz bypass, secret exposure, flag leak exposing data or actions, instance down or a 5xx storm, including one your own probe caused): write one line to $RUN/<N>/URGENT.md right away, then continue.

Finish
- Delete what you created; list leftovers in $RUN/<N>/cleanup.md.
- Run python3 -I $RUN/src/scripts/rc/scan_secrets.py on every evidence file; rewrite any hit.
- Final reply, max 15 lines: counts pass/finding/blocked/n-a, top findings (id, severity, release_blocking, one line), what you could not test and why.
```

## Charter add-ons

**C1 Route and page sweep**
```
Charter focus C1: open every page (all web/pages/*.json routes, plus the `mirror.legacy_route` twin of each record that declares one; a page without a mirror has no twin) as uiadmin AND as each non-admin persona and anon.
For each: HTTP status, console errors, failed network calls, broken layout at 1280 px and 768 px (phone widths are out of scope), empty states, links that 404. When a page's status, final URL or refusal looks wrong, compare it with the baseline for the same persona (GET only).
With each feature flag that is OFF: guarded pages must redirect or 404 consistently and must not render data; nav items for disabled features must be absent.
Check the bootstrap data embedded in pages (<script id="agnes-bootstrap">, its routes list) and report which disabled or admin-only paths it exposes to non-admins.
```

**C2 RBAC**
```
Charter focus C2: build a persona x resource x surface matrix (REST, UI, CLI, MCP). For every admin-only API row in your slice, call it as a non-admin persona and expect 401/403 with no data.
Check grants, data packages, collections and sharing: a persona sees exactly what its grants allow, on every surface (no MCP/CLI path that bypasses the REST check).
Check agent scope = owner grants intersected with agent scope (and caller grants when someone else runs it).
Compare with tests/remote/test_rbac_matrix.py and report the gaps it does not cover.
```

**C3 Auth and tokens**
```
Charter focus C3: session-only routes refuse PATs and vice versa as designed; PAT create/list/revoke and lifetime limits; revoked/expired tokens are rejected everywhere (REST, MCP HTTP, CLI), including MCP OAuth access and refresh tokens after revocation.
Login/logout/redirect flows: open redirects in next/return params, redirect loops, forced password change, invite and reset tokens (single use, expiry).
MCP: query-parameter tokens when the switch is off; a token in a URL is never logged or echoed.
Create your own throwaway users for destructive auth tests; never change the seeded personas' passwords. Report token presence only as set/not set.
```

**C4 Chat and agents**
```
Charter focus C4: chat streaming (interrupt, reconnect after a network drop longer and shorter than the reconnect budget, long answer), uploads (PDF, image, oversize, wrong type), approvals (an unanswered approval is never treated as allow), decision panel, drafts per conversation, inline results.
Agents: create/run/cancel, tool policy, report-action runs, schedules incl. late schedules, triggers, per-user caps. Voice only if its flag is on.
Budget: at most 25 LLM turns for the whole charter; prefer short prompts. Model checks are read-only.
```

**C5 Concurrency**
```
Charter focus C5: for every create/update action in your slice whose handler you have read, fire 5-10 parallel identical requests on your own objects and judge them against the endpoint's contract: where it has a uniqueness constraint (slug, name), an idempotency key, a lease or a version precondition, exactly one winner and the others 409 or idempotent; where identical requests legitimately create independent objects (each gets its own id), every one succeeds and nothing is half-written. In both cases no 500.
Leases and locks (agent runs, syncs, jobs): two runners cannot hold the same lease; a cancelled job stops.
Dedup of notifications and memory items. Keep load small; this is not a load test.
```

**C6 Query, catalog, CLI**
```
Charter focus C6: query guards (forbidden statements, file access functions, huge results, timeouts), table-level access per persona, metadata disclosure (names of tables you have no grant to).
Catalog pages and APIs, refresh modes, data packages overview.
CLI: use the RC CLI the lead installed at $RUN/venvs/cli/bin/agnes (check `--version` matches the RC; also test the instance's own installer, /cli/install.sh, run with `env -i PATH="$PATH" HOME=$RUN/C6/installer-home` so whatever it installs, through uv or pip --user, lands in that throwaway HOME and never in the operator's; `self-upgrade` and `self-update` run only from a disposable copy, a venv at $RUN/venvs/C6-upgrade with the same wheel installed, never from the shared $RUN/venvs/cli that the other charters use), and run every CLI command from its workspace in the clean environment of the shared prompt (`mkdir -p $RUN/C6/workspace && cd $RUN/C6/workspace && env -i PATH="$RUN/venvs/cli/bin:$PATH" LANG="${LANG:-C.UTF-8}" HOME=$RUN/C6/home AGNES_CONFIG_DIR=$RUN/C6/home/.config/agnes AGNES_LOCAL_DIR=$RUN/C6/workspace AGNES_SERVER=$AGNES_RC_URL AGNES_NO_UPDATE_CHECK=1 $RUN/venvs/cli/bin/agnes ...`), sign in with a persona PAT (never the operator's own profiles), and EXECUTE every CLI command in your slice, not only --help: read commands as an admin persona and as analyst_a, compared with the matching REST call (same answer, same refusal); mutating commands only as a create-read-update-delete lifecycle on your own objects after reading the command's code. Commands with a global side effect (sync, reprocess, migrate, restart, mail) are n/a with the effect named.
```

**C7 Flags, admin, observability**
```
Charter focus C7 (the only charter allowed to toggle flags; restore every change).
1) Read $RUN/baseline/server-config.before.json and list every flag that is OFF. A flag whose record says it is not editable or not live (restart-only) is never toggled: its ON checks are n/a: restart-only flag.
   A select switch (a mode, not on/off; its record carries value_label) is not OFF or ON: test each of its documented modes in its own window, reading and restoring the mode by its value_label, never as a boolean.
2) For every OFF switch that gates a surface (read its registry entry in $RUN/src/app/switches.py and the code that consumes it; a behaviour or policy switch such as an auto-share or URL-strictness setting does not hide a surface and is checked for its documented behaviour instead), without toggling: call the gated API routes (admin and non-admin) with GET, its MCP tools via a direct tools/call even if absent from tools/list, its pages and nav items. A gated surface that returns data or performs an action = finding, release_blocking=yes. A write to an OFF feature is sent only after reading the handler, on your own object.
3) POST /api/admin/server-config: try writing a locked key through a section that has one editable key (deep-merge). Locked keys must not change.
4) Client exposure: page bootstrap data and the JS bundle for disabled-feature routes or config values.
5) On/off pairs: toggle ONE flag on, run its checks (including the items other charters marked "[in C7 window]"), delete every object you created while it was on, toggle it off (restoring the source too: when the snapshot says default or preset, remove the overlay key rather than writing the default value), verify it is gone again (no cached leftovers). Log every toggle with a UTC time in $RUN/C7/flag_log.md; keep each window as short as possible.
6) Migration head, /readyz, switch registry (new switches and documented defaults, locked switches cannot be saved), audit rows for new routes.
7) At the end, GET server-config and diff sections and feature_flags (effective, source) against the snapshot; fix and report any difference.
```

**C8 Breadth and new features**
```
Charter focus C8: everything new since <prev> per $RUN/scope/mapping.md: flipped React pages compared with their `mirror.legacy_route` twin (same data, same actions; new pages without a mirror have none), new features end to end once on your own objects, sanitized HTML surfaces (try script/iframe/onerror payloads), model list and pricing (read-only), notifications, store and marketplaces, semantic layer and glossary.
Sweep GET rows by script per persona first (status, shape, no 5xx, no data for the wrong persona), then one create-update-delete lifecycle per feature area. Items marked [in C7 window] run only while C7 has that flag on; otherwise blocked: flag OFF, awaiting C7 window.
```

## Second-pass add-ons

Launched after the selected charters report, in either mode, for rows they left blocked. Each gets the shared prompt with `<N>`
set to the charter id plus `b` (e.g. `C6b`), and its slice is a file of row
ids, not an owner.

**C6b, rows a charter left blocked (typically CLI rows checked with --help only)**
```
Charter focus <N> (second pass). Your slice is exactly the row ids in $RUN/prompts/<N>_rows.txt, rows the first pass left blocked; its notes are in $RUN/<first-pass charter>/.
Execute each row for real (not --help): read rows as an admin persona and analyst_a against REST; mutating rows as a lifecycle on your own rcqa-<run_id>-<N>- objects after reading the code; global side effects are n/a with the effect named.
Write statuses with the SAME row ids to $RUN/<N>/coverage_status.csv. The exploratory session may be 30 minutes.
```

**C7b, checks waiting for a flag window**
```
Charter focus C7b (second pass; like C7 you may toggle live flags, one at a time, and restore each).
Your slice: every coverage row and must-check item another agent left blocked because a flag was OFF or "awaiting C7 window" (grep $RUN/*/coverage_status.csv and $RUN/*/checklist.md). Group them by flag; per live boolean surface gate: ON (logged with UTC time in $RUN/C7b/flag_log.md), run the group, delete every object you created while it was on, OFF (restoring the source as C7 does), verify gone. Restart-only flags: n/a: restart-only flag. Wallet-style features that need provisioning beyond the flag: blocked: not provisioned.
A select switch is handled like C7 handles it: set the mode the item needs (logged with its value_label and UTC time), run the group, delete what you created, restore the snapshot's value_label and source.
Write coverage rows with their original ids and checklist items as "<charter>:<item>" to $RUN/C7b/coverage_status.csv. Finish with the server-config diff against the snapshot.
```

## ISTQB wave add-ons

Full mode only, launched once C1-C8 have reported. No inventory slice; the add-on is the
checklist, each item recorded as `NEW-<N>-<k>`.

**W2A Boundary values and decision tables**
```
Focus W2A: for each documented numeric limit in scope (read it in $RUN/src): n-1, n, n+1, 0, negative, non-integer, huge. Respect the size limits of the shared prompt; prove an availability problem at the smallest size that shows it.
Decision table persona x resource x surface (REST, MCP, CLI); every cell one case in $RUN/W2A/evidence/cases.jsonl, reusing C2/C6 results where they cover a cell.
Empty, maximal and malformed inputs on the new write endpoints, on your own objects only. Do not refile clusters already found by the charters (grep their findings first).
```

**W2B Accessibility, compatibility, usability**
```
Focus W2B: axe-core (WCAG 2.2 AA) on the React pages and key Jinja pages as uiadmin and analyst_a; keyboard-only paths through login, chat send, library item, admin access; Chromium, WebKit and Firefox at 1280 px and 768 px (phone widths are out of scope); a short heuristic pass on the new pages. Read-only browsing, at most 2 chat turns. Report third-party requests a page makes (fonts, avatars, analytics) with what they carry.
```

**W2C Performance**
```
Focus W2C: p50/p95 of the hot routes (/api/health, /api/v2/catalog, /api/query, /api/me, main page loads, chat first token at most 2 turns) on the RC AND on the baseline, 30 interleaved samples each, then 10-20 parallel requests. A p95 regression over 50% on a hot route is a finding.
Pathological inputs on read/search endpoints answer fast with 4xx and leave /api/health unchanged. Stalls seen while other agents run are recorded with UTC times and checked against their logs before they are reported as defects.
```
