### Fixed
- Hold the SPA bundle's transitive `dompurify` at 3.4.16 or above and
  `source-map-js` at 1.2.2 or above, clearing two advisories that had no pull
  request because the automated security updates for them could not resolve a
  path on their own.
- Rebuild the vendored `app/web/static/vendor/mermaid.min.js` so the DOMPurify
  it carries is 3.4.16 rather than 3.4.0, closing the last reachable copy of
  the sanitizer advisory. The bundle is the one the legacy chat injects for a
  ` ```mermaid ` fence and the one a published artifact loads from
  `/_static/mermaid.min.js`, and it is a checked-in artifact outside pnpm, so
  the override above never reached it. It is now built by
  `scripts/vendor/mermaid/build.sh`, alongside the vendored Three.js and
  CodeMirror bundles, which pins mermaid, DOMPurify and esbuild itself and
  refuses to write the file if DOMPurify resolves to anything else. Copying a
  newer upstream `dist/mermaid.min.js` would not have cleared the advisory —
  mermaid's published bundle carries its own DOMPurify, held below the fixed
  version. Mermaid itself moves 11.16.1 → 11.17.2; diagrams, the strict
  security level and the `globalThis["mermaid"]` entry point are unchanged.
