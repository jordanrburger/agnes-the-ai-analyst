### Internal
- Built a React `IndexPage` implementation of the `/admin/sync` table registry
  (filterable table list, per-table download, full-sweep trigger, last-run
  banner, summary cards) alongside the existing Jinja page. Not yet served —
  the `web/spa-routes.json` entry stays `spa: false` and the Jinja template
  keeps answering production traffic at `/admin/sync`, now also mirrored at
  `/_legacy/admin/sync` for side-by-side comparison.
