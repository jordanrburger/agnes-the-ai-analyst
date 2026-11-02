### Changed
- Menus, selects, pickers and tables from the shared component library now use
  Agnes's own hover, selected and backdrop colours, so a hovered item no longer
  looks selected (most visible in the classic look and in dark mode).

### Internal
- `.design/design-system-requests.md` is on main, re-checked against
  `@keboola/design` 16.1.0: DS-01, DS-02 and DS-17 to DS-23 shipped, DS-04 and
  DS-15 partly. The new look's card radius now uses the library's
  `--radius-card`, and unused StatCard overrides are gone.
