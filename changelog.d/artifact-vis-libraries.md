### Fixed
- **Artifacts design-system sample charts were empty and Mermaid diagrams
  never rendered.** The style guide and starter template pointed a chart
  library at an empty `chartjs_url`, and the Mermaid initializer used a
  `type="module"` `import` the vendored build (an IIFE with no default
  export) can't satisfy under the artifacts reader host's CSP. Both now use
  `/_static/`-served assets and a classic `<script>` tag.

### Added
- **Nine more visualization libraries vendored for Artifacts**, all served
  only from `/_static/` under the reader host's CSP: Apache ECharts, D3 (with
  `topojson-client` and an offline 1:110m world topology for choropleths),
  Tabulator, Three.js (a custom-built classic-script bundle with
  `OrbitControls`, since upstream ships no UMD build), KaTeX (with its fonts
  inlined as `data:` URIs), Cytoscape.js, anime.js and Rough.js — alongside
  the existing Chart.js addition. The `artifact-publisher` skill gained a
  `references/visualizations.md` with a recipe per library and documents
  that an applied design system's Google Fonts link does not load in a
  published artifact.

### Changed
- **Artifacts `/_static/` assets are cached for a day instead of an
  immutable year**, so a release that upgrades a vendored library reaches
  readers promptly under its unchanged file name.
