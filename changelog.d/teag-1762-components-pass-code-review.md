### Fixed
- **A page built with Agnes's own report components is no longer held for an
  admin.** A viewer-mode page whose only scripts are `/_static/agnes-components.js`
  and Chart.js (the report starter's skeleton, a page of `<agnes-kpi>`,
  `<agnes-table>`, `<agnes-chart>` and filters) now passes the security check
  without a model call, and a page that adds its own script is reviewed with an
  account of what the components do with the rows. Versions already held stay
  held until an admin re-runs their check or a new version is published.
