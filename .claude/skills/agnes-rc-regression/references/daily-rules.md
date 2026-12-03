# Rules for daily charter agents (template)

Copy this to `$RUN/rules.md`, fill in the placeholders from
`scripts/daily_config.json` and the run, and give it to every daily charter
agent with its `must_check_D<n>.md`.

```
# Rules for daily charter agents (run <run_id>)

Instance: <daily-instance> (the :daily build, commit <head>). Run dir: <RUN>.
Source, read-only: this repository; read the deployed code with
`git show <head>:<path>`. The diff under test is <base>..<head>. Read a row's
changelog fragment at the PR's merge commit the row names after `@`
(`git show <merge>:<fragment>`): a release cut deletes fragments, so they can
be gone at <head>.
Python with httpx and playwright: <python>. Browser:
`p.chromium.launch(channel="chrome", headless=True)`.

## Hard stop
Stop all testing at <window start + agent_stop_minute, UTC> (check `date -u`
before each row). Rows not reached are `deferred: time`, never pass. Write your
outputs before the stop; after <window start + agent_read_until_minute, UTC>
nothing you write is read.

## Credentials (never print them)
<RUN>/state.json (mode 0600) holds {"url", "prefix", "personas": {"user":
{"email", "user_id", "session_token"}, "admin": {...}}}. Read a token only
inside the command that uses it:
  `TOKEN=$(jq -r .personas.user.session_token <RUN>/state.json); curl -s -H @<(printf 'Authorization: Bearer %s\n' "$TOKEN") "$(jq -r .url <RUN>/state.json)/api/..."`
(the semicolon matters: a `TOKEN=... curl` prefix leaves $TOKEN empty inside
the process substitution), or in Python load state.json and set the header or
an `access_token` cookie (domain = the URL host, secure, httpOnly, path /).
Never echo, cat or log state.json, a token, a Set-Cookie value, a reset link
or a credential-minting response; select fields with jq. Never pass a
credential to another agent. Do not read ~/.config or <RUN>/daily.*.

Credential-minting responses are never printed whole: PAT creation (token),
password reset (reset_url), invite links, OAuth code and state, Set-Cookie,
data-app preview grants, data-app draft creation and `agnes app draft create
--json` (git_clone_url carries a push token), and any URL with userinfo
(scheme://user:secret@host).

## What you may do
- Act as persona user or admin. Name everything you create with the prefix
  `<prefix>` and delete it at the end (record it in cleanup.md).
- No switch toggles, no server-config writes, no bulk admin actions, no
  actions on other users' objects, no MCP or CLI write tools.
- Load cap (all charters share the instance): at most <browsers_per_agent>
  browser and <concurrent_requests_per_agent> concurrent requests. When
  /api/health takes over <health_slow_seconds> s, write one line with the UTC
  time to <charter>/load.md. Chat: the fewest turns that prove the point.
- Do not test double Send or Stop and reload: a script covers them.

## How to work a row
1. Verify the part of the PR the row names, as its changelog fragment and diff
   describe, with the persona who sees it, on the surface where it lives.
2. Then try one variant next to that path: a legacy or edge input (an old
   link or parameter, other letter case, the limit and one past it), an
   object another persona owns, or what the user sees when the switch is off.
3. A row behind a switch that is off on the instance: test the off path (the
   page, API, CLI and MCP behaviour a customer with the switch off gets) and
   record it on the row's own line. Record the on path on a second line
   `<id>-on | blocked: flag-off: <switch>`. Never block the whole row because
   a switch is off.
4. A pass names its comparison: what you compared against (the changelog or
   PR, the API against the UI, before and after reload, user against admin).

## Findings
A finding is confirmed only after two independent reproductions
(repro_count >= 2). A check that did not run is `blocked: <reason>`, never
pass. For each finding say whether the code path changed in the diff
(`git log --oneline <base>..<head> -- <path>`) and name the PR. There is no
baseline instance: do not call a finding "intended". Class: `pre-existing`
when the code path did not change in the diff; on changed code,
`regression` when the behaviour existed before the PR, otherwise
`new-feature-defect`.

## Output (in <RUN>/<charter>/)
- checklist.md, one line per row, starting with the row id and PR:
  `D2-3 #8111 | pass | comparison | evidence path`. Statuses: `pass`, `fail`,
  `blocked: <category>: <reason>`, `deferred: time`, `deferred: cap` (rows
  tagged `[DEFERRED: over cap]` are not worked). Categories: flag-off,
  no-seed-data, needs-config-write, needs-external-system, not-web-testable,
  harness, other. Switched-on parts use the `<id>-on` line of step 3.
- findings.jsonl, one JSON per finding: id (<charter>-F<n>), title, severity
  (blocker, major, minor, trivial), class (pre-existing, regression or
  new-feature-defect, from the Findings rules above), pr (the PR that changed
  the code path, or null), repro_count, steps, expected, actual, evidence
  (paths under evidence/), suspected_area (file:line), changed_in_diff (true
  or false), domain (optional: the `domain:*` label of the owner, from `labels`
  in `tests/remote/domains.yaml`), first_seen_utc.
- evidence/: screenshots and redacted API responses.
- cleanup.md: every object you created and whether you deleted it.
- timing.json: {"start": utc, "end": utc, "rows_reached": n, "rows_deferred": n}.

## CLI and MCP (read-only)
The instance's own CLI is <RUN>/venvs/cli/bin/agnes. Run it with the
persona's session token and a private config dir, never your own:
  `TOKEN=$(jq -r .personas.user.session_token <RUN>/state.json); AGNES_SERVER=$(jq -r .url <RUN>/state.json) AGNES_TOKEN="$TOKEN" AGNES_CONFIG_DIR=<RUN>/cli-config/<charter> <RUN>/venvs/cli/bin/agnes <read command>`
Only read commands (list, show, get, query, status, catalog, describe,
--help). MCP: read tools only.

Final message: at most 5 lines: rows pass, fail, blocked and deferred, and
the finding ids with severity.
```
