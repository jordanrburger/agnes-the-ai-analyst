### Internal
- SPA `IndexPage`/`IndexBody` pattern: an optional `onRowActivate` prop makes
  a whole table row or card clickable (row actions and other interactive
  descendants stay exempt, and a text-selection drag no longer activates the
  row) — the first ingredient for hosting a record-detail side panel from a
  list page. Existing consumers are unaffected.
- New `SidePanel` pattern (`web/src/patterns/`): a thin, URL-addressable
  wrapper over `@keboola/design`'s `Sheet` for a right-side record view over
  an `IndexPage`, controlled via `open`/`onOpenChange` so a route can drive it
  from a search param and make the open panel a deep link.
