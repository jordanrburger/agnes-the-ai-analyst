### Fixed
- Hold the SPA bundle's transitive `dompurify` at 3.4.16 or above and
  `source-map-js` at 1.2.2 or above, clearing two advisories that had no pull
  request because the automated security updates for them could not resolve a
  path on their own. The vendored `app/web/static/vendor/mermaid.min.js` the
  legacy chat loads is outside pnpm and still carries DOMPurify 3.4.0.
