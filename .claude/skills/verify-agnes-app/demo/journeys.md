# Two journeys, every state

**Real** is data the product produced through its own path; **simulated** is
an answer from a named scenario (`scripts/scenario.sh use <name>`), which puts
the "Simulated: …" mark on the page; **unsupported** has no way to show it yet.
Every simulated body is the endpoint's own answer: the empty ones were read
from a fresh instance, the error ones are a `500` with `{"detail": "Simulated failure"}`,
the loading ones delay the real answer by 8 s. Capture a loading state with
`look.sh --while-loading <path>`: without it `look.sh` waits for the network
to go quiet and photographs the loaded page.

## Artifacts: list → detail → comments

| State | `/artifacts` (list) | `/artifacts/<id>` (detail) | Comments on the detail |
|---|---|---|---|
| Content | Real: 10 artifacts after launch | Real: `Q3 revenue review`, 3 versions | Real: 4 threads, open with replies, addressed, dismissed, a mention |
| Empty | Simulated: `artifacts-list-empty` | Real: an artifact with one version (`Returns policy FAQ`) | Real: `Store traffic dashboard` has no threads; simulated for any artifact: `artifact-comments-empty` |
| Error | Simulated: `artifacts-list-error` | Simulated: `artifact-detail-error` | Simulated: `artifact-comments-error` |
| Loading | Simulated: `artifacts-list-loading` | Simulated: `artifact-detail-loading` | Simulated: `artifact-comments-loading` |
| Many items | Real: `seed-demo.sh --many artifacts` adds 60 (`Store report 01`…`60`, tag `demo-many`); `--remove-many artifacts` takes them off every page | Real, any of the 60 | Unsupported: no many-threads set |
| No permission | Real: Leo sees 9, not `Board pack, December` | Real: `Board pack, December` is owner-only; as Leo the page says "You can't open this artifact" and `GET /api/artifacts/<id>` is `404` | Real, the same page |

## Agent → schedule → run

There is no data link from a Space to an agent in the product (a Space is an
artifact; an agent reaches artifacts only through content grants), so this
journey starts at the agent.

| State | `/agents` (list and agent) | `/agents?view=scheduled` (schedules) | A run (click a run in the agent's Activity) |
|---|---|---|---|
| Content | Real: 5 agents; needs you, running too long, healthy, one with a long name | Real: 4 schedules | Real: report card and transcript (`demo-run-rev-2`) |
| Empty | Real: the built-in `default` agent has no runs or schedules; simulated for every agent: `agent-runs-empty` | Simulated: `agent-schedules-empty` | Unsupported: a run always has its prompt |
| Error | Simulated: `agent-runs-error` | Simulated: `agent-schedules-error` | Simulated: `agent-run-error` |
| Loading | Simulated: `agent-runs-loading` | Simulated: `agent-schedules-loading` | Simulated: `agent-run-loading` |
| Failed, needs you, running too long | Real: `demo-run-rev-3`, `demo-run-camp-2`, `demo-run-close-1`, `demo-run-stock-2` | Real | Real |
| Many items | Real: `seed-demo.sh --many agents` adds 24 agents and `KPI digest (many runs)` with 80 runs on one schedule; `--remove-many agents` | Real, the same | Real, any of the 80 |
| No permission | Real: agents are private to their owner; as Leo the list is the empty welcome and `GET /api/v1/agents/revenue-watcher/runs` is `404` | Real, the same | Real, the same |

The agents index cannot be empty: every person has the built-in default
agent, so there is no `agents-list-empty` scenario.

A scenario answers only the endpoints it names. Counts other endpoints
compute stay real: with `artifact-comments-empty` the detail header still
reads "2 open comments" from `GET /api/artifacts/<id>`. Say so when you show
such a state, or add a rule for that endpoint too. The Simulated pill sits at
the top centre and can cover a header control visually; clicks pass through
it.

A scenario that matches a request made after the page has loaded (opening a
run) shows the mark only from the next page load; `scenario.sh show` or
`GET /__sandbox/scenario` says what is active.

## No permission, step by step

Dev mode (one acting identity, look through another):

1. Open `/admin/users`, open **Leo Varga**, ⋯ → **View a page as them**.
2. Open `/artifacts`, then the address of `Board pack, December` (take its id
   from `/api/artifacts` before step 1), then `/agents?open=revenue-watcher`.
3. Leave view-as from the banner. View-as is read-only: Request access does
   nothing while it is on.

Real-auth mode (act as the person):

1. Launch with `AGNES_VERIFY_AUTH=real` (or `reset-demo.sh` with it); the
   seed gives every invented person a password in
   `state/personas/<email>/password`.
2. `scripts/persona.sh leo.varga@lindenbrook.example` mints Leo's PAT; sign in
   on `/login` with that email and password to click as that person.
3. Leo has no group: `GET /api/catalog/tables/lb_orders` is `403`; Jonah
   (Finance) gets `403` on it and `200` on `lb_budget`; Mara (Sales,
   Leadership) gets `200` on both.
