# Agnes verification map

The maintained source for driving Agnes's user-facing features. Read this
index, then use the matching feature file as the recipe. Launch, Doctor,
Evidence and Cleanup live in [`../SKILL.md`](../SKILL.md).

## Baseline preconditions

- An instance launched by this run (`preview_start` `agnes-verify`, or
  `scripts/launch.sh`) printing `launch: READY`, and `scripts/doctor.sh`
  printing `doctor: OK`. The recipes use port `9100`; outside the Browser pane
  use the port `scripts/port.sh` prints.
- These recipes are written for an empty instance, which a launch on a normal
  branch gives. On a `proto/*` branch the launcher seeds the demo world (`../SKILL.md` →
  *Demo world and scenarios*); launch with `AGNES_VERIFY_SEED=0` there to
  follow them literally.
- The signed-in user is `dev@localhost`, an Admin. On an empty instance nothing else is seeded: no
  data source, no registered tables, no chat grant, no LLM.
- Never drive an instance this run did not start.

## Driving conventions

- `cli` below means `.claude/skills/verify-agnes-app/scripts/cli.sh`; pass
  absolute paths to it.
- `curl` calls go to `http://127.0.0.1:9100` with no credentials (the dev
  session).
- Browser steps name elements by role and accessible name as the Browser
  pane's `find`/`read_page` reports them.
- Keep commands literal. Restore nothing by hand: cleanup deletes the whole
  state directory.

## Proof and skip reporting

- Evidence goes to `<run dir>/evidence/<feature-id>/` (see `SKILL.md` →
  Evidence).
- Every mutation is followed by a read-only second view of the stored value.
- An unreachable path is reported with the attempted command and the unmet
  precondition, never as verified through a different path.

## Feature entry contract

Each feature file has an H1, one paragraph on the user-visible behavior, then
exactly these H2s in order: `Sub-features` (short IDs, one line each), `How to
get to it (user POV)`, `Driving it with the browser pane and cli` (starts with
`Preconditions:`, then labeled steps pairing an action, the exact command and
the observable result), `Gotchas`. No implementation detail beyond stable
handles, routes, commands and required state.

## Features

- [Artifacts](./artifacts.md) — publish a document from the CLI, see it in the
  artifacts list, read its stored content back.
- [Catalog and query](./catalog-query.md) — list the tables you can reach and
  run SQL server-side, with no data source configured.
- [Agent profiles](./agent-profiles.md) — create a named agent and see it in
  the CLI and on `/agents`.
- [Server configuration](./server-config.md) — change a live setting in
  `/admin/server-config` and read it back from the history.
- [Web chat](./web-chat.md) — the chat page and its onboarding rail; a real
  turn needs the docker provider and an LLM key.
- [Data apps](./data-apps.md) — link and create apps, share them, collect
  rows into an app-owned table; deploying needs the runner and fails locally.
- [Library](./library.md) — list what your agents can draw on and add or
  remove a plugin from the CLI and the page.
- [Personal Knowledge Repository](./knowledge-repository.md) — create a private
  git copy of a Scout vault, push with git, see refusals and the admin erase.
- [Access administration](./access-admin.md) — create a person, a group, a
  membership and a grant, and see them on `/admin/access`.
- [Issue reporting](./issue-reporting.md) — report a problem from the Help
  menu or the CLI, then reply and resolve it as an admin.
