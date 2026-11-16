# People chart highlights — design

Status: draft for the product owner's approval (2026-11-16). Ticket: TEAG-1705.
Lands as W7, a PR stacked on W6 (#7467); gates A and B are not changed by it.

## Intent

The product owner wants to look at the Reporting lines chart through ready-made
lenses — "show me only the agents", the leaders, a unit, the things that need
fixing — the way the CRM's org chart has a "Map details" switch (People, Time
off, Goals, Portfolio). He chose the CRM's model on purpose: the chart stays
whole and a lens changes what stands out and what each card says, instead of
pruning the tree.

The chart is served a branch at a time (D78): the browser only knows what is
open. A lens that only marks what is already loaded would hide most matches in
a real company, so the server counts matches under every card and can open the
chart along the way to all of them ("Show where"). That was the product owner's
explicit choice over a web-only lens.

## Goals

- One row of lenses on the chart: **Everyone**, **My unit**, **Leads**,
  **Agents**, **Needs fixing** (the last for admins only).
- A **Unit** picker that narrows any lens to one unit and below, as the list's
  Unit filter does.
- A lens keeps every card, draws the matching cards as today and mutes the rest.
- A closed card says how many matches sit under it ("7 agents below").
- **Show where** opens the chart along the paths to every match in the company,
  200 at a time, and says when there are more.
- On a matching Needs fixing card, the reason replaces the counts line.
- The lens and the unit live in the URL with the list's parameters and
  meanings, so moving between Reporting lines and Everyone keeps them.
- REST, CLI and MCP get the same parameters (rule 8).

## Non-goals

- Pruning or filtering the tree (rejected: the chart must stay whole).
- Free-form filter combinations or saved views (the CRM's saved views are a
  separate feature; not asked for).
- A Needs fixing view on the Everyone list (the list's search has no such
  view; adding one is a separate change).
- Counts on the lens tabs (D22: no query just to count; only the active lens
  is counted, in its summary line).
- New data: every lens is computed from what the reporting-lines graph and the
  directory already hold.

## Anti-goals

- A lens that silently misses matches in closed branches (the reason the server
  part exists).
- A second vocabulary or a second meaning: My unit, Leads, Agents and Unit mean
  on the chart exactly what they mean on the list, with the same counts.
- Counting or naming agents the viewer may not see (the chart draws only what
  the API returns, D79).
- Telling an admin to fix something they cannot fix (a manager who is hidden on
  purpose is not a gap).

## Constraints

- People section rollout switch `people` (default off) gates everything; no new
  switch, because the whole People section has not shipped (rule 19 is met by
  the section's switch).
- The chart is the shared `OrgChart` pattern; it is extended with props, not
  forked (D47 step 3). Export PNG/SVG must draw the muted state and a note's
  warning tone.
- `src/people/tree.py` builds the whole graph in memory per call; lenses are
  computed on that graph, so their cost is one walk plus, for My unit, Unit and
  Needs fixing, one batched lookup over all listed people.
- Hidden people (`people.hidden_groups`) stay out of every count.
- No comments in code, changelog fragment, user docs page for People in the same
  PR, GLOSSARY entry for "Needs fixing" (rule 17: "needs attention" already
  means Workflow readiness and D32 maps a run's needs_attention to "Needs you").

## Approaches considered

1. **Prune on the server** — the API returns only matches and their chains.
   Shows "only agents" literally, but the product owner rejected losing the
   whole chart.
2. **Highlight in the browser only** — mute non-matching loaded cards. Cheap
   (web only), but matches in closed branches are invisible; rejected.
3. **Lenses with server counts and Show where (chosen)** — the server marks
   matches, counts them under each card and can open the paths to all of
   them; the web mutes, labels and opens. Costs parameters across REST, CLI
   and MCP, which the product owner accepted.

## Decided by the product owner (2026-11-16)

- Lenses, CRM style, not filters.
- Presets: Agents, Leads, My unit / a unit, and a lens for directory problems.
- Closed branches: count under the card plus Show where.
- The problems lens is called **Needs fixing** and covers people and agents.

## The design

### What the reader sees

```
People   [Reporting lines] Everyone  Units
         (Everyone) (My unit) (Leads) (Agents) (Needs fixing)
Find a person…
[From: the top] [Unit: Any ▾] Expand all  Collapse all  Display
7 agents in the company · Show where
┌ Ugo Brandt ┐ (muted)
│ Chief Executive Officer · Lumen Labs
│ 3 reports · 60 in all · 7 agents below
```

- The lens row replaces the chart's views row (People / People and agents,
  D77). **Show agents** moves into the Display menu next to Levels shown, so
  Everyone with agents placed is still one click away. The Agents lens places
  agents by itself.
- The Unit picker sits in the controls row for every lens: "Unit: Any" by
  default, any unit from `GET /api/directory/units`, written to `unit=` as the
  list does. With Everyone and a unit, the unit's people are the matches.
- Under the controls, one quiet line for the active lens (Everyone without a
  unit has none): what matches and how many in the company, then **Show
  where**. Past 200: "Showing 200 of 340 · Show the next 140". With nothing
  matching: "No agents in the company you can see." and no Show where.
- Matching cards look as today; every other card is muted. A card with matches
  under it adds "· N agents below" (the lens's noun, through the shared plural
  helper) to its counts line; the line truncates with its full text on hover.
- Needs fixing puts the reason in place of the counts line, in warning tone:
  "No manager in the directory", "Manager isn't in the directory", "Reports in
  a loop", "Deactivated", "Not reported by Okta since Nov 3", "Accountable
  person isn't in the directory". The status label a card already shows for
  deactivated or not reported is then not repeated.
- Show where opens the chart along every path to a match (removing the "+ N
  more here" stubs on those paths) and leaves other branches as they were;
  Collapse all returns to the start. Fit runs after it.
- Switching lens or unit reopens the chart on its default line, as switching
  People / People and agents does today.
- Find a person, My place, the breadcrumb and the focus view keep working; the
  focus view mutes and labels its cards the same way.

### Lenses

| Lens (URL `group=`) | Matches | Who sees it |
|---|---|---|
| Everyone (none) | with `unit=`, the unit's people; else nothing is highlighted | everyone |
| My unit (`my_unit`) | people placed in the viewer's unit(s) or below, resolved exactly as the list's My unit (`placed_unit`, an ambiguous viewer's candidate units) | everyone in the directory; refused for a viewer outside it, as the list does |
| Leads (`leads`) | people someone reports to (the list's definition: `directory.managers()`) | everyone |
| Agents (`agents`) | agent nodes; places agents (`include_agents`) | callers who may see agents; an agent session is refused with a readable message |
| Needs fixing (`needs_fixing`) | a person whose manager isn't listed (not counting a manager hidden by `people.hidden_groups`), who sits in a manager loop, who is deactivated or not reported, or who has no manager and nobody under them; an agent whose accountable person isn't listed | admins with admin rights active (the same check the admin pages use, not `sees_private_agents`) |

`unit=<path>` narrows any lens to people (and agents, when placed) in that unit
or below, with the list's resolution and meaning (`--unit` is "Keep one unit
and below"). My unit and `unit=` together match the overlap, as on the list.

The no-manager rule: someone at the top with reports is the top of the company
and is fine; someone at the top with nobody under them is most likely missing a
manager. Matches at the top (no manager, manager not listed, loop) are always
top cards, so for them the summary line and Show where do the work, not "N
below".

### API

`GET /api/directory/reporting-lines` gains:

- `highlight`: `my_unit | leads | agents | needs_fixing`, empty for none.
  `agents` implies `include_agents=true`. `needs_fixing` without active admin
  rights answers `403 reporting_lines_highlight_forbidden`; `agents` from an
  agent session answers `409 reporting_lines_agents_unavailable`; `my_unit` for
  a caller outside the directory answers `409 reporting_lines_view_unavailable`
  (the list's `view_unavailable`); an unknown value answers 422. Every refusal
  carries a `message` that says what to do.
- `unit`: a unit path; narrows the highlight, or is the highlight with no
  `highlight`.
- `reveal`: when true, the answer also includes the chain from the start to
  each match, matches taken in tree order, at most 200 (`REVEAL_PAGE`).
- `reveal_offset`: skip this many matches (for the next 200).

Every node gains `highlight_match` (bool, false without a highlight),
`highlight_below` (matches strictly below it at any depth, 0 without a
highlight) and, for `needs_fixing`, `fix_reason`
(`manager_not_listed | manager_cycle | deactivated | not_reported | no_manager
| accountable_not_listed`, null otherwise). The answer gains `highlight_total`
(matches the caller may see in the company, or under `root` when given) and
`highlight_revealed` (how many matches this answer opened). Existing fields
keep their meaning.

The same parameters and fields reach `agnes directory reporting-lines`
(`--highlight`, `--unit`, `--reveal`, `--reveal-offset`; the human output marks
matches and prints "N below" on closed lines) and the MCP tool
`directory_reporting_lines` (`highlight`, `unit`, `reveal`, `reveal_offset`), so
an agent can answer "which agents are in Sales".

### Server computation (in `src/people/tree.py`)

1. Build the graph as today (with agents when `highlight=agents`), keeping the
   set of people whose manager is hidden.
2. Compute the match set over every listed node: agents by id prefix; leads
   from the managers set; my unit and unit with the list's placement helpers
   over all listed people (one batched read, shared with search so counts
   agree); needs fixing from `root_reason`, children, the hidden-manager set and
   the account status of all listed people (one batched read, the helpers
   `ensure` uses).
3. One post-order walk from the starts adds `highlight_below`.
4. With `reveal`, add each match's chain (from `root` when given) to the
   included set, matches in tree order from `reveal_offset`, at most 200; a
   match at the top joins the starts the way `focus` does.
5. Fill the per-node fields while building `nodes`, as for the other counts.

### Web

- `OrgChartNode` gains `muted?: boolean` (a muted opacity token, also in
  export); the export draws a note in its `noteTone` colour. The lens summary
  line is a slot on `OrgChart` (`summary`), so the pattern owns its spacing.
  Catalogue row and story updated (D47 step 3).
- `features/people`: the lens row (`ViewTabs`), the Unit picker (composed from
  the feature's existing unit picking), the summary line with Show where, and
  the mapping in `orgChartNodes.tsx` (counts line, "N below", reason, muted).
  `useReportingLines` adds the parameters to its base query; Show where asks
  from the current start with `reveal=true` and opens what it returns.
- `peopleView.ts`: the chart reads `group`, `unit` and `agents` as the list
  does; `group=needs_fixing` is chart-only and the list ignores it. The Units
  tab's **Open in chart** adds `unit=<path>`. A new D81 in
  `frontend-decisions.md` records the lens row (amends D77's chart views).
- The lens row shows Needs fixing only when admin rights are active, from the
  same signal the admin navigation uses.

### Docs and parity

- `app/user_docs` People page: the lenses, Unit, Show where, who sees Needs
  fixing.
- `docs/` reference for the endpoint and the MCP tool description.
- `GLOSSARY.md`: "Needs fixing" (directory problems an admin can fix).
- One `changelog.d/` fragment.

### Tests (basic coverage of a new feature, rule 13)

- `src/people/tree.py`: each lens's match set (My unit equal to the list's
  count on the same data), `highlight_below` on a closed branch, reveal paging,
  hidden people and hidden managers left out, the three refusals.
- `orgChartNodes`: muted, "N below" and reason mapping.
- Verified by running it: the local real-auth instance and zs-test (dev image of
  W7), each lens, Unit, Show where on a company larger than the first page,
  export.

## Calls made by the builder (please check)

1. The lens row replaces People / People and agents; Show agents moves to
   Display.
2. Unit is a picker for every lens with the list's meaning, not a separate
   lens.
3. Only the active lens is counted (summary line), no counts on the tabs.
4. "N below" joins the counts line; a Needs fixing reason replaces it.
5. Switching lens or unit reopens the default line, as switching views does
   today.
6. Needs fixing is for admins with active admin rights; a lone person at the
   top counts, the top of the company does not; a hidden manager is not a gap.
7. API name `highlight` (not "layer"); the UI never says "highlight" or "layer".
8. Show where opens 200 matches at a time.
9. No new rollout switch; `people` covers it.
10. W7 stacked on W6 instead of folding into gate B.

## Left to the builder

Exact copy of notes and the summary line, the muted opacity token, how the Unit
picker is composed, test file placement, CLI human output layout.
