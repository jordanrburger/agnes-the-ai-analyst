# People: light up several things at once

## Intent

On People, a person wants to see leads, agents and who is away on one org chart
and one list at the same time. Today Display's **Light up** switches allow at
most one on (D88): turning one on turns the previous one off. The switches look
independent, so people expect them to combine.

## Goals

- Any combination of the Light up switches can be on at once; a card or row is
  lit when it matches **any** of them (OR).
- The org chart opens the paths to every match, fades the rest and counts the
  matches under each card, exactly as one highlight does today, over the union.
- The List keeps only the rows that match any lit highlight.
- A lit card or row says which highlights it matches.
- Old links (`?hl=leads`) keep working.

## Non-goals

- AND ("leads who are away"). Not asked for.
- Changing Who, Include agents, Groups' own controls, Levels shown or Reset.
- Changing what any single highlight matches.

## Anti-goals

- Counts that double-count a card lit by two highlights.
- Revealing paths 200 at a time per highlight instead of over the union.

## Approaches

- **A. Server takes several highlights and returns the union (chosen).**
  `highlight` on `GET /api/directory/reporting-lines` and `view` on
  `GET /api/directory/people` repeat; the server computes one match set, so
  counts, reveal paging and totals stay correct. Each node and row says which
  highlights it matches. CLI and MCP mirror it (sync-map).
- B. Web only, one request per highlight merged in the browser: double counts
  and broken reveal paging. Rejected.
- C. Several on the chart only, List stays single: one Display behaving two
  ways on two tabs, against D88. Rejected.

## Design

### Address

`?hl=` holds a comma-separated list in the fixed order of `PEOPLE_HIGHLIGHTS`
(`?hl=leads,agents,away`). One value parses as today. Unknown values are
dropped. `?groups=` stays valid whenever `groups` is among them. Old `group=`
links map as today.

### Display (`PeopleDisplay.tsx`)

- Every Light up switch toggles on its own; nothing turns another off.
- Each lit switch shows its one-line explanation.
- The trigger summary lists the lit highlights after Who ("Display · Whole
  company · Leads, Agents, Away"); with more than three, "· 4 lit".
- Include agents stays forced on, with its reason, while Agents or Coverage
  gaps is among the lit ones.
- Groups' controls and the key row behave as today whenever Groups is lit.
- Reset to default leaves none lit.

### Chart (`reporting-lines`)

- `highlight` repeats (up to every value); `access_group` is allowed when
  `access_group` is among them. The existing refusals apply per highlight
  (`needs_fixing` without admin rights, `agents` from an agent session,
  `my_unit` unplaced).
- `my_unit` is not combinable: it is only the default lens when Who is My unit
  and nothing is lit, as today.
- `_highlight` runs once per highlight and the matches are united; `reasons`,
  `operations_count`, `coverage_reason`, `coverage_detail` and `fix_reason` are
  filled for the highlights that are lit.
- Each node gains `highlight_lenses`: the lit highlights it matches, in the
  fixed order. `highlight_match`, `highlight_below`, `highlight_total` and
  reveal work on the union unchanged.
- `include_agents` is forced when `agents` or `coverage` is lit, as today.

### List (`/people`)

- `view` repeats for the server views (`leads`, `agents`, `operations`,
  `coverage`, `away`); the server keeps rows matching any of them and each row
  gains `matched_views`. `view_counts` is unchanged (per view). Ordering: the
  `operations` order (most questions first) applies only when `operations` is
  the only view; otherwise the usual order.
- Groups and Needs fixing stay client sources. When either is lit together with
  server views, the page loads the server union with the existing bounded
  `searchAll` and merges the client rows into it, de-duplicated and sorted by
  name, as the client path already sorts.
- The "why" column shows one short entry per matched highlight; Away until
  shows whenever Away is lit.

### Card marks

A lit card on the chart, and a lit row on the List, show which highlights it
matches only when more than one highlight is lit: a quiet `Badge` per matched
highlight with its Light up label, in the node's `badges`. With one lit,
nothing changes. Exact look is the builder's call within D61 and D99 (soft
badge, no colour meaning beyond the label).

### CLI and MCP

- `agnes directory reporting-lines --highlight` repeats; `agnes directory
  search --view` repeats if the command has `--view`.
- MCP `directory_reporting_lines` `highlight` accepts a list of strings (a
  single string still works); same for the search tool's `view`.

### Docs

- Rewrite D88's "at most one on" in place as a new decision D102 that
  supersedes that part of D88, and add the `Superseded in part by D102` line.
- `app/user_docs/people.md`: several highlights combine.
- `changelog.d/people-light-up-several.md`.

## Calls made after the builder check

- **Refusals fail the whole call.** If any listed highlight is refused
  (`needs_fixing` without admin rights, `agents` from an agent session), the
  request answers that highlight's error as today. The web never sends one it
  may not use: it already drops `fixing` for a non-admin before building the
  request, and does the same per item.
- **`everyone` and `my_unit` do not combine.** On `/people`, `view` repeated
  with either of them answers 422 `people_view_not_combinable`; alone they work
  as today, including `view_unavailable`.
- **Who still narrows.** With Who = My unit or A unit, `unit` narrows the union,
  exactly as it narrows one highlight today.
- **Server keys in payloads.** `highlight_lenses` and `matched_views` carry the
  server names (`leads`, `agents`, `operations`, `coverage`, `away`,
  `access_group`, `needs_fixing`); the web maps them to Light up labels with the
  maps `peopleScope.ts` already has.
- **Always present.** `highlight_lenses` and `matched_views` are on every node
  and row, empty when nothing matched or nothing is lit.
- **Merged list bound.** When Groups or Needs fixing is lit with server views,
  the merged list uses the bound the Groups path already has and says it is cut
  the same way; the views' counts stay the server's `view_counts`.

## Left to the builder

- Badge look and order on the card, within D61/D99.
- Whether `highlight` validation lives in a helper shared by REST, CLI and MCP.
- Test coverage: one API test for the union (counts once, lenses listed) and the
  web model's `hl` parsing; no more.
