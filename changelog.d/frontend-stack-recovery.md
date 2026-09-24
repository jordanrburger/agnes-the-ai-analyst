### Fixed

- An operator brand's colours never painted inside the React SPA. The brand
  tokens and the design system's own tokens were scoped to the same two
  elements at equal specificity, and the bundle's stylesheet loads from the
  body while the brand rule sits in the head — so the cascade settled the tie
  on document order and the design system always won. Each compound in the
  brand selector is now doubled, which matches exactly the same elements at
  twice the weight.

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
