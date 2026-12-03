# Runbook: find what makes the Brain slow

For an agent, run by hand or on a schedule, that measures how fast the Brain
pages load on a live instance, finds why the slow ones are slow, and proposes
fixes. It reads and measures; it changes nothing on the instance.

## 1. Measure

```bash
.venv/bin/python -u -m scripts.eval.brain_page_speed --profile <agnes-profile> \
  --out <history-folder>/runs --previous <history-folder>/runs/<last>.json
```

The script signs in with the `agnes` CLI profile's token (as the browser
cookie and as a bearer token), opens the Brain's start page (`/knowledge`),
takes every page in its side menu plus one detail page of each kind (a topic,
a subject, a definition, a Brain Score set, a memory domain), and loads each
`--runs` times in headless Chromium: the first load cold, the rest warm. Then it
calls each GET API URL those pages used on its own, `--api-repeats` times
(POST calls, such as a stream ticket, are timed only in the page). A run that
lands on the sign-in page stops with an error instead of timing it.
It needs the Python Playwright browser once: `.venv/bin/playwright install
chromium`. It runs the full Chromium in its new headless mode, the same browser
as a visible window but without one; `--headed` shows the window. Prod load
times swing by 2x within minutes, so judge medians of several loads, not one
run, and keep `--runs` at 3: every load starts a dozen heavy calls that real
users wait behind. A run takes a few minutes and sends one request at a
time, so it is safe against production.

It writes `<timestamp>.json` (every load, every API call with start, duration,
size and `Server-Timing`) and `<timestamp>.md` (the summary tables, with the
change against `--previous` where it is 10 % or more).

What the numbers mean:

| Field | Meaning |
|---|---|
| `settled_ms` | Navigation start to the end of the last API response: when the page has all its data. The main number. |
| `lcp_ms` | Largest Contentful Paint. It can come before `settled_ms` when a skeleton is the largest element. |
| `tbt_ms` | Total Blocking Time from long tasks: main-thread work (rendering, parsing). |
| `api_waves` | How many API calls ran one after another instead of together. Each wave adds a round trip. |
| `js_kb_transfer` | JavaScript downloaded on a cold load. |
| `html_kb` | The SPA document, which carries the bootstrap payload. |
| API `ttfb_ms_median` | Server time for one call alone, without the browser. |
| `long_lived_requests` | Streams and requests open over 20 s, left out of `settled_ms`. |

Targets to judge against: warm `settled_ms` under 1500, `lcp_ms` under 2500,
`tbt_ms` under 200, `api_waves` at most 2, API median under 500 ms, and nothing
worse than the previous run by 20 % or more.

## 2. Find the cause

Take the pages and endpoints furthest from target, worst first, and stop
after five findings that each have evidence and a place in the code.

- **A slow endpoint** (high `ttfb_ms_median`). Find its route by
  searching `app/api` for the path's last fixed segment (`:id` marks an id),
  read the handler and
  what it calls. Look for: a query per item in a loop, the same data read
  twice, work that could be computed once per change instead of per request,
  blocking or CPU-heavy work on the event loop (CONTRIBUTING.md → *Keep the
  event loop free*), and a payload larger than the page shows. To count the
  queries a request makes, run the app locally with `DEBUG=1`
  ([`verify-agnes-app`](../../.claude/skills/verify-agnes-app/SKILL.md)); the
  `agnes.db.postgres` logger prints each statement. To check a query plan on
  the instance, follow [querying-production-db.md](../runbooks/querying-production-db.md):
  read-only transaction, `EXPLAIN` only.
- **An endpoint much slower in the page than alone** (its `duration_ms` in a
  load against its `ttfb_ms_median`). The calls a page starts together wait
  for each other on the server: look at the size of the threadpool and of the
  database connection pool, at synchronous handlers that hold a worker, and at
  work on the event loop that stalls every request. Fewer, cheaper calls per
  page help as much as a faster single call.
- **Many `api_waves`.** A query that waits for another one's result. Find the
  page's queries under `web/src/routes/<path>.tsx` and
  `web/src/features/knowledge/`; look for `enabled:` that depends on other
  data, a query started only inside a child component, or data a route loader
  could prefetch.
- **The same endpoint more than once in one load.** Different query keys for
  the same data, or a `staleTime` that is too short.
- **High `tbt_ms`.** Heavy rendering: a long list without virtualisation, a
  graph layout on the main thread (the knowledge Map), a computation in render
  that `useMemo` would keep.
- **Large `js_kb_transfer` or `html_kb`.** Build the bundle
  (`pnpm --dir web install && pnpm --dir web build`) and look at the chunk
  sizes for the route; check what the bootstrap in the SPA document carries.
- **Cold much slower than warm.** Caching headers on static assets, fonts, or
  a server cache that is empty on the first call.

A UI fix stays inside the design system: components from `@keboola/design`
and the archetypes in `web/src/patterns/` (CLAUDE.md rule 11). A backend fix
follows the rules for its area in CLAUDE.md.

## 3. Report

Each finding states: the page or endpoint, the number now and the target, the
cause with file and line, the fix, the expected gain in milliseconds, and the
effort (small, medium, large). A finding seen in an earlier run keeps its id;
one that no longer shows is marked fixed with the run that showed it.

Write the report in two parts: first, for people, a short page with the
trend, the five pages people wait for longest and the three fixes worth doing
next, without file paths; second, for agents, every finding in full.
