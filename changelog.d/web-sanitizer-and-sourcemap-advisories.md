### Fixed
- Pin the web bundle's transitive `dompurify` to 3.4.16 and `source-map-js` to
  1.2.2, clearing two advisories that had no PR because the automated security
  updates for them could not resolve a path on their own.
