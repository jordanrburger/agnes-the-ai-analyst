# 06 — What stays out of the shared graph?

Type: grilling
Status: resolved
Blocked by: 01

## Question

Personal memory, chat conversations, sensitive categories, and table rows: which of these may
ever become claims? Table access policies do not reach the graph (spec §2), so a row value in
the graph escapes any row filter or column mask.

## Recommendation for Jordan (not a decision)

- Personal memory and chat conversations stay out. Only organisational memory scopes (`all`,
  `group:`) qualify, using `Scope.organisational`.
- Table rows stay out, with one exception: an admin-named entity list on a table with no
  access policy, refused while a policy is attached. Only the names enter, never other
  columns.
- Sensitive categories stay out by default, using the corrections and exclusions already built
  for documents.

## Ruling (Jordan, 4 Nov)

Accepted as recommended, as one of the defaults that came with the ticket 03 ruling.
