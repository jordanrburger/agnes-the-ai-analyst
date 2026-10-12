### Fixed
- Hold the SPA bundle's transitive `dompurify` at 3.4.16 or above and
  `source-map-js` at 1.2.2 or above, clearing two advisories that had no pull
  request because the automated security updates for them could not resolve a
  path on their own.
- Rebuild the vendored `app/web/static/vendor/mermaid.min.js` so the DOMPurify
  it carries is 3.4.16 rather than 3.4.0, closing the last reachable copy of
  the sanitizer advisory. The bundle is the one the legacy chat injects for a
  ` ```mermaid ` fence and the one a published artifact loads from
  `/_static/mermaid.min.js`, and it is outside pnpm, so the override above
  could not reach it. It is now built from the npm package by
  `pnpm --dir web run build:vendor-mermaid` — mermaid's own published
  `dist/mermaid.min.js` carries a DOMPurify below the fixed version, so copying
  the upstream file would not have cleared it. Mermaid itself moves 11.16.1 →
  11.17.2; diagrams, the strict security level and the `globalThis["mermaid"]`
  entry point are unchanged.
