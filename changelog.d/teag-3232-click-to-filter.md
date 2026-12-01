### Added
- **Readers can click a bar or a table row to filter the rest of an artifact.** A bar `<agnes-chart>` or an
  `<agnes-table>` with `drill="<param>"` sets that reader parameter from the clicked value (`drill-column`
  picks the raw column, `drill-for` limits the targets, `drill-clears` resets child choices such as the
  campaign when the account changes). The clicked component keeps all its own bars or rows and marks the
  picked ones; a line above it shows the choice with *Reset*, which works even after an error or an empty
  result, and a chart lists its bars under *Choose values* for keyboard and phone readers. Clicks and
  `<agnes-filter>` changes are applied as one step after a short pause, so no in-between combination is ever
  run and an earlier answer never replaces a newer one. Each click is a filtered run under the artifact's
  existing hourly limit. The artifact-publisher skill documents it with an account, campaign, ad group example.

### Changed
- **On a public snapshot, filters say "Sign in to filter these numbers" instead of failing.** For a reader
  who is not signed in, `<agnes-filter>`, `<agnes-time-filter>` and click-to-filter charts and tables are shown
  turned off with that note, and the published numbers stay; before, picking a value replaced them with
  "Filtered numbers are unavailable". Signed-in readers, password links and embeds are unchanged.

### Fixed
- **A report filter no longer says "No number on this page takes …" while the report is still loading.** It
  shows *Loading options* until the report's queries are known, then offers its choices.
