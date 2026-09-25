### Fixed

- An operator brand's colours never painted inside the React SPA. The brand
  tokens and the design system's own tokens were scoped to the same two
  elements at equal specificity, and the bundle's stylesheet loads from the
  body while the brand rule sits in the head — so the cascade settled the tie
  on document order and the design system always won. Each compound in the
  brand selector is now doubled, which matches exactly the same elements at
  twice the weight.

- `AGNES_SPA_DEV_SERVER` is now read only under `LOCAL_DEV_MODE`. It names the
  origin every SPA page loads its scripts from, and a deployed instance has no
  Vite dev server to point at, so outside dev mode the value has no legitimate
  meaning and is ignored rather than validated.

### Internal

- The parity and a11y gates now run with `named_browse_destinations` enabled,
  so `/memory` and `/data-packages` are gated as the pages they render rather
  than as redirect stubs. `/activity` and `/corporate-memory` are skipped with
  reasons: both are unconditional redirects whose content is gated under the
  path they redirect to.
- Re-recorded `web/gates/a11y-allowlist.json` against the current tree — the
  gate's first baseline on the pages it now audits. Net +7 entries (39 added,
  32 removed); every addition is a pre-existing `color-contrast` or
  `scrollable-region-focusable` finding on a page the allowlist had never
  seen, each carrying the recorder's "fix the finding or replace this text
  with the real reason" note. The allowlist is shrink-only from here.
- The gates' `serve.sh` records the owning port in each data directory's
  marker and refuses to wipe one a still-running server on another port owns.
  Two ports sharing an explicit `AGNES_GATES_DATA_DIR` both found their own
  marker, and the second `start` deleted the first server's live state.
- `frontend-gates.yml` regenerates `web/src/api/schema.d.ts` from the OpenAPI
  snapshot and fails on a diff. The typecheck believed a stale generated file,
  so a backend route change type-checked green against an API that no longer
  looked like that.
- A guard couples the first `spa: true` route to the image being able to serve
  it: the bundle is gitignored and dockerignored and the Dockerfile has no Node
  stage, so a flip without the build stage the plan pairs it with would render a
  shell whose script 404s in production.
