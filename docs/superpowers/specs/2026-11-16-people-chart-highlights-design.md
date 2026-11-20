# People page rework and chart lenses (W7) — design

Status: approved by the product owner on 2026-11-16 ("Yes, build W7" on the
People review v4 artifact). Ticket: TEAG-1705. Lands as W7, a PR stacked on W6
(#7467); gates A and B are not changed by it. The review that this document
implements is the private Agnes artifact "People v Agnes: proč, kde jsme a nová
stránka (v4)".

## Intent

The first click-through of the People page (16 Nov) found the chart more or
less right but the page around it odd: switches that do nothing or cannot be
turned off, a third tab for units, a breadcrumb that repeats the chart, a focus
view nobody understood, two export buttons, and a click on a person that throws
the reader onto another page. The product owner also asked for ready-made
lenses on the chart ("show me only the agents"), modelled on the CRM's org
chart "Map details" switch: the chart stays whole and a lens changes what
stands out.

## Goals

1. Two tabs: **Org chart** and **List** (were Reporting lines, Everyone,
   Units). The Units tab, its unit tree and its unit detail pane go.
2. The same views row on both tabs: **Everyone**, **My unit**, **Leads**,
   **Agents**, and **Needs fixing** for admins with admin rights active. On the
   List a view filters (as today); on the Org chart it highlights and the chart
   stays whole.
3. A **Unit** filter on both tabs with the list's meaning (one unit and below),
   including the "Not in the directory" choice that the Units tab held. Under
   the chart controls one line says who leads the chosen unit and how many
   people and agents are in it.
4. Agents are shown by default on both tabs. The chart's People / People and
   agents row goes; the chart's Display menu gets an **Agents** checkbox next to
   Levels shown; the List keeps its Show agents facet, on by default.
5. Chart toolbar: Colour by unit is always on (no toggle); Compact goes; the
   breadcrumb goes; Export PNG and Export SVG become one **Export…** button that
   opens a dialog; Find a person, Expand all, Collapse all, Levels shown, Fit,
   zoom, 100%, My place and the minimap stay.
6. The "From:" chip shows only while the chart starts from someone (from the
   person panel's **Start chart here**) and always has a ×; at the top there is
   no chip.
7. **Show focus view** and the focus view go. A person's team (manager,
   reports, agents, colleagues under the same manager) is in the person panel.
   Below 640px the page opens the List tab.
8. A click on a chart card or a list row opens a **person panel** (docked
   `SidePanel`, a sheet on a phone) instead of navigating; **Open profile** in
   the panel goes to the full page. The open person is in the URL
   (`?person=`).
9. Lenses: matching cards as today, the rest muted; a card with matches under
   it says so ("· 7 agents below"); a summary line with the count in the company
   and **Show where**, which opens the paths to every match, 200 at a time.
10. REST, CLI and MCP get the lens parameters (rule 8).

## Non-goals

- Pruning the tree, free-form filter combinations, saved views.
- Counts on the views row on the chart (the list keeps its `view_counts`).
- A Needs fixing view on the List (the list's search has no such view).
- New data or a migration.

## Anti-goals

- A lens that silently misses matches in closed branches.
- Words or meanings that differ between the chart and the list.
- Counting or naming agents the viewer may not see (D81).
- Telling an admin to fix what they cannot fix (a manager hidden on purpose).
- Losing what the Units tab gave: the "Not in the directory" list and links to
  a unit from a person's card must still land somewhere useful.

## Constraints

- The `people` rollout switch covers all of it; no new switch (rule 19 is met
  by the section's switch, which has not shipped).
- Shared patterns are extended, not forked (D47 step 3): `OrgChart` gains muted
  cards, a summary slot, an export dialog and loses compact, the colour toggle
  and crumbs; `SidePanel` is used as is. Catalogue rows and stories follow.
- `src/people/tree.py` builds the whole graph per call; lenses are computed on
  it with one walk plus, for My unit, Unit and Needs fixing, one batched read
  over all listed people.
- Hidden people (`people.hidden_groups`) stay out of every count.
- No comments in code; one changelog fragment; the People user docs page, the
  endpoint docs, GLOSSARY ("Needs fixing") and a frontend decision D84 in the
  same PR.

## Approaches considered

1. Prune on the server — rejected: the chart must stay whole.
2. Highlight in the browser only — rejected: matches in closed branches vanish.
3. **Lenses with server counts and Show where — chosen.**

For the page: keeping three tabs and only adding lenses was rejected by the
product owner's feedback; folding Units into a filter and the focus view into
the person panel was chosen.

## Lenses

| View (`group=`) | Matches | Who sees it |
|---|---|---|
| Everyone (none) | with `unit=`, that unit's people; else nothing highlighted | everyone |
| My unit (`my_unit`) | people placed in the viewer's unit(s) and below, resolved as the list's My unit (`placed_unit`) | everyone in the directory; a viewer outside it is refused as on the list |
| Leads (`leads`) | people someone reports to (`directory.managers()`) | everyone |
| Agents (`agents`) | agent nodes the viewer may see | callers who may see agents; an agent session gets a readable refusal |
| Needs fixing (`needs_fixing`) | a person whose manager isn't listed (not a hidden manager), in a manager loop, deactivated, not reported, or alone at the top (no manager, no reports); an agent whose accountable person isn't listed | admins with admin rights active |

`unit=` narrows any lens to that unit and below with the list's resolution;
My unit and `unit=` together match the overlap, as on the list.

## API

`GET /api/directory/reporting-lines` gains `highlight`
(`my_unit | leads | agents | needs_fixing`), `unit`, `reveal` (bool) and
`reveal_offset` (int). `agents` no longer needs `include_agents` from the web:
the web always sends `include_agents=true` unless the Agents checkbox is off.
Refusals: `needs_fixing` without active admin rights `403
reporting_lines_highlight_forbidden`; `agents` from an agent session `409
reporting_lines_agents_unavailable`; `my_unit` for a caller outside the
directory `409 reporting_lines_view_unavailable`; unknown value 422; each with
a `message`.

Each node gains `highlight_match`, `highlight_below` and `fix_reason`
(`manager_not_listed | manager_cycle | deactivated | not_reported | no_manager |
accountable_not_listed`). The answer gains `highlight_total` and
`highlight_revealed`. With `reveal`, the chains from the start to each match
(tree order, from `reveal_offset`, at most 200) join the included set; a match
at the top joins the starts as `focus` does. CLI `agnes directory
reporting-lines --highlight --unit --reveal --reveal-offset`; MCP
`directory_reporting_lines(highlight, unit, reveal, reveal_offset)`.

## Web

- `peopleView.ts`: views `chart | list` (`units` and old links redirect: a
  `view=units&unit=X` link goes to the List with `unit=X`); `group` read on
  both tabs; `agents` defaults on (an explicit off is stored in the URL as
  `agents=0`); `person=` for the panel; `layout=focus|list` redirects to the
  chart (or the List below 640px). `unitHref` links to the List with `unit=`.
- `routes/people/index.tsx`: two hooks, no `ListPanePage`; below 640px with no
  explicit `view` the List opens.
- The chart page: views row = lenses; toolbar Find a person, Filter (Unit),
  Display (Levels shown, Agents); controls Expand all, Collapse all, the From
  chip only when started from someone, Export…; the summary line with Show
  where; the person panel docked beside the chart.
- The List page: views as today plus the Agents default on; Unit filter with a
  "Not in the directory" option that shows the accounts outside the directory
  (today's `OutsideDirectory` content); a row click opens the person panel.
- `OrgChart` pattern: `muted` on a node; `summary` slot; `onExport` replaced by
  a built-in **Export…** dialog (format PNG/SVG; the whole chart as open, only
  what is on screen, or the branch from the selected card; include agents,
  photos, only highlighted cards and their paths, transparent PNG background);
  no Compact, colour always on, no crumbs; the note keeps its `noteTone` in the
  export. `OrgChartFocus` and `features/people/FocusView.tsx` go (a profile's
  Team section moves to the panel's team block, reused on the profile page).
- Person panel: avatar or photo, name, title, unit, status; manager, reports
  and agents counts, colleagues; first three Responsibilities and Capabilities;
  agents they answer for (an agent: owner, backup, escalation); actions Open
  profile, Start chart here, Report a correction. Esc and × close it.

## Docs, parity, tests

- User docs `app/user_docs/people.md` rewritten for two tabs, views, Unit,
  lenses, the person panel and export; endpoint and MCP descriptions updated;
  GLOSSARY "Needs fixing"; D84 in `.claude/rules/frontend-decisions.md`
  (supersedes D79's three tabs and the focus view of D83); the patterns
  catalogue row for `OrgChart`; one changelog fragment.
- Tests (basic coverage of a new feature, rule 13): the tree lenses (match
  sets, My unit equal to the list's count, `highlight_below`, reveal paging,
  hidden managers, the refusals); `peopleView` redirects; the node mapping
  (muted, "N below", reason); the export dialog's choices. Existing tests for
  removed parts (focus view, Units tab, compact) are deleted with them.
- Verified by running it: the local real-auth instance with the gate B mocks,
  then zs-test on the W7 dev image.

## Calls made by the builder (approved with v4)

1. Tabs Org chart and List; views on both tabs; only the active lens counted.
2. Switching lens or unit reopens the chart on its default line.
3. Needs fixing for admins with active rights; lone person at the top counts,
   the top of the company does not; a hidden manager is not a gap.
4. Show where opens 200 at a time.
5. The four open questions in v4 §09 are taken as proposed: the Unit filter
   replaces the Units tab entirely; a phone opens the List; Start chart here
   stays with a clearable chip; the export choices as listed.
6. No new switch; W7 as its own PR on W6.

## Left to the builder

Exact copy, the muted opacity token, how the Unit picker and the panel are
composed from existing parts, test placement, CLI human output layout.
