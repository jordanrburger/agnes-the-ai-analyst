# Vendored third-party assets

These files are committed verbatim — no build step — so the cloud-chat
web UI works on a fresh deployment without an offline asset pipeline.

## marked.min.js

- **Project:** [marked](https://github.com/markedjs/marked) — Markdown parser
- **Version:** 12.0.2
- **License:** MIT
- **Source:** https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js
- **Used in:** `app/web/templates/chat.html` (rendering assistant Markdown
  replies in the `/chat` web UI).

## highlight.min.js

- **Project:** [highlight.js](https://github.com/highlightjs/highlight.js) — syntax highlighter
- **Version:** 11.10.0 (CDN "common" build — ~30 languages incl. bash, sql,
  python, json, yaml, javascript)
- **License:** BSD-3-Clause
- **Source:** https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.10.0/highlight.min.js
- **Used in:** `app/web/templates/chat.html` (code-block highlighting inside
  the `/chat` web UI) and `admin_chat.html`.

## highlight.min.css

- **Project:** highlight.js — `styles/github.min.css` theme
- **Version:** 11.10.0
- **License:** BSD-3-Clause
- **Source:** https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.10.0/styles/github.min.css

## mermaid.min.js

- **Project:** [mermaid](https://github.com/mermaid-js/mermaid) — diagrams from text
- **Version:** 11.17.2
- **License:** MIT
- **Source:** **built, not downloaded** — `scripts/vendor/mermaid/build.sh`,
  which pins mermaid, DOMPurify and esbuild exactly, bundles
  `scripts/vendor/mermaid/entry.mjs` into one classic-script IIFE and writes
  this file. Same provenance pattern as `three.iife.min.js` and
  `codemirror.min.js`. The published `dist/mermaid.min.js` carries its own
  DOMPurify, held upstream below the version that fixes GHSA-mmhx-hgw6-hjvh,
  which is why this is built rather than copied from
  `https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js` as it used to
  be; the script overrides that pin and fails rather than writing a bundle
  carrying the wrong one. Rebuild rather than hand-edit, and verify the output
  still ends with the `globalThis["mermaid"]` assignment below.
- **Used in:** `app/web/static/js/chat.js` (` ```mermaid ` fences in assistant
  replies) and the artifacts reader's `/_static/mermaid.min.js`.
- **Size:** 3.5 MB — by far the largest asset here, so it is **not** loaded
  with the page. `renderMermaidBlocks()` injects the script only when a
  message actually contains a diagram, and caches the promise for the session;
  a user who never sees one never downloads it. Do not move it into a
  `<script>` tag in the template.
- **Why the single-file build and not the ESM one:** `mermaid.esm.min.mjs`
  code-splits and fetches its own chunks at runtime, which a verbatim
  single-file vendoring cannot serve. This build ends with
  `globalThis["mermaid"] = …`, so a plain script tag is enough.

## chart.umd.min.js

- **Project:** [Chart.js](https://www.chartjs.org) — canvas-based charting library
- **Version:** 4.5.1
- **License:** MIT
- **Source:** https://cdn.jsdelivr.net/npm/chart.js@4.5.1/dist/chart.umd.min.js
- **Used in:** Artifacts (`src/artifacts/designkit.py::_chart_script`, the
  design-system style guide and starter template) via `GET /_static/
  chart.umd.min.js` under the artifacts reader host's CSP. UMD build
  (`window.Chart`, no ES module `import`) with no `eval`/`new Function` and
  no Worker use, so it runs unmodified under `script-src 'self'
  'unsafe-inline'` with no `'unsafe-eval'` and `worker-src 'none'`.
- **Size:** 203.6 KB (68.9 KB gzip). No `eval`/`new Function`/`new Worker`/
  `importScripts`/`fetch`/`XMLHttpRequest` hits at all.

## echarts.min.js

- **Project:** [Apache ECharts](https://echarts.apache.org) — interactive
  charting and visualization library
- **Version:** 6.1.0
- **License:** Apache-2.0
- **Source:** https://cdn.jsdelivr.net/npm/echarts@6.1.0/dist/echarts.min.js
- **Used in:** Artifacts, via `GET /_static/echarts.min.js`, for authored
  content that wants richer/interactive charts than Chart.js covers (see the
  artifact-publisher skill's Visualizations section). IIFE/UMD build
  (`window.echarts`), no Worker use. Contains one `new Function` call, in the
  legacy geoJSON-string-loading fallback that only runs when `JSON.parse` is
  unavailable — dead code in every browser Agnes targets, so it never fires
  under this CSP's `worker-src 'none'`/no-`unsafe-eval` posture in practice.
- **Note:** this is a large bundle (~1.1 MB); like `mermaid.min.js` it should
  be requested by content that actually draws a chart, not linked
  unconditionally.
- **Size:** 1095.6 KB (359.6 KB gzip). No `eval`, no `new Worker`/
  `importScripts`, no `fetch`/`XMLHttpRequest`; one `new Function` as
  described above.

## d3.min.js

- **Project:** [D3](https://d3js.org) — data-driven document manipulation
- **Version:** 7.9.0
- **License:** ISC
- **Source:** https://cdn.jsdelivr.net/npm/d3@7.9.0/dist/d3.min.js
- **Used in:** Artifacts, via `GET /_static/d3.min.js`, for bespoke
  visualizations the higher-level chart libraries don't cover. UMD build
  (`window.d3`), no Worker use. Contains one `new Function` call inside the
  DSV (CSV/TSV) parser's automatic object-row converter
  (`d3.csvParse`/`d3.tsvParse` called without an explicit row accessor);
  under this CSP (no `'unsafe-eval'`) that specific call throws. Authors who
  need DSV parsing should pass an explicit row function, or — per the skill
  guidance to inline data rather than parse text at runtime — avoid it by
  embedding pre-shaped JSON instead. Every other D3 module (selections,
  scales, shapes, force layout, etc.) is unaffected.
- **Size:** 273.2 KB (90.3 KB gzip). No `eval`, no Worker use. One
  `new Function` hit as described above; four `fetch(` hits, all inside the
  optional `d3-fetch` convenience module (`d3.json`/`d3.text`/`d3.blob`/
  `d3.buffer`) that no Agnes recipe calls — `connect-src 'none'` would refuse
  the request if a caller did.

## topojson-client.min.js

- **Project:** [topojson-client](https://github.com/topojson/topojson-client) — TopoJSON → GeoJSON conversion
- **Version:** 3.1.0
- **License:** ISC
- **Source:** https://cdn.jsdelivr.net/npm/topojson-client@3.1.0/dist/topojson-client.min.js
- **Used in:** Artifacts, via `GET /_static/topojson-client.min.js`, paired
  with `world-countries-110m.js` below to turn the vendored topology into
  GeoJSON features for `d3.geoPath` or `echarts.registerMap` — offline, no
  runtime fetch of a topology file.
- **Size:** 7.0 KB (2.5 KB gzip). No `eval`/`new Function`/`new Worker`/
  `importScripts`/`fetch`/`XMLHttpRequest` hits.

## world-countries-110m.js

- **Project:** [world-atlas](https://github.com/topojson/world-atlas) —
  pre-built TopoJSON world topologies
- **Version:** 2.0.2 (the `countries-110m.json` topology, 1:110m resolution)
- **License:** ISC
- **Source:** https://cdn.jsdelivr.net/npm/world-atlas@2.0.2/countries-110m.json,
  wrapped as a plain script assigning `window.AGNES_WORLD_110M` (regenerated
  by `scripts/vendor/world-atlas/build.sh`) — `connect-src 'none'` means an
  artifact cannot `fetch()` a `.json` topology at runtime, so this ships it
  as a global instead, the same reason `_remote_attach` avoids the network
  for extraction and unrelated to it in every other way.
- **Used in:** Artifacts, via `GET /_static/world-countries-110m.js`, for an
  offline world choropleth recipe (`topojson.feature(AGNES_WORLD_110M,
  AGNES_WORLD_110M.objects.countries)` then `d3.geoPath`, or
  `echarts.registerMap`).
- **Size:** 105.6 KB (37.8 KB gzip). Pure data — no script logic, so no
  `eval`/`new Function`/`Worker`/`fetch` surface at all.
- **Regenerating:** `bash scripts/vendor/world-atlas/build.sh`.

## tabulator.min.js / tabulator.min.css

- **Project:** [Tabulator](https://tabulator.info) — interactive data-table library
- **Version:** 6.5.3
- **License:** MIT
- **Source:** https://cdn.jsdelivr.net/npm/tabulator-tables@6.5.3/dist/js/tabulator.min.js
  and .../dist/css/tabulator.min.css
- **Used in:** Artifacts, via `GET /_static/tabulator.min.js` +
  `GET /_static/tabulator.min.css`, for sortable/filterable data grids richer
  than a plain HTML table. UMD build (`window.Tabulator`).
- **Constraints the skill states explicitly:** construct with an inline
  `data: [...]` array, never an `ajaxURL` (Tabulator's remote-loading and
  remote-filter/sort/pagination modes call `fetch`/`XMLHttpRequest`, blocked
  by `connect-src 'none'` and pointless offline anyway); `paginationMode:
  "local"`; no persistence module (`persistence: false` / omitted) — there is
  no storage available in the sandboxed origin, and `localStorage` access
  from an opaque-origin `<iframe>` throws.
- **Size:** JS 437.9 KB (99.3 KB gzip), CSS 27.8 KB (3.8 KB gzip). No
  `eval`/`new Function`/`new Worker`/`importScripts`. Two `fetch(` and one
  `XMLHttpRequest` hit, both inside the ajax/remote-data modules named above
  — unused by the inline-data pattern the skill mandates.

## three.iife.min.js

- **Project:** [Three.js](https://threejs.org) — WebGL 3D rendering, core +
  the `OrbitControls` and `BufferGeometryUtils` addons
- **Version:** 0.186.1
- **License:** MIT
- **Source:** **built, not downloaded** — upstream has shipped no UMD/IIFE
  build since r161 (ES modules only). `scripts/vendor/three/build.sh` pins
  the exact version, bundles `scripts/vendor/three/entry.mjs` (core +
  `OrbitControls` + `BufferGeometryUtils` only — no loader that needs the
  network, no DRACO/KTX2 decoder, no Worker) with esbuild 0.28.2 into one
  classic-script IIFE assigning `window.THREE`, and writes this file. Same
  provenance pattern as `codemirror.min.js` below.
- **Used in:** Artifacts, via `GET /_static/three.iife.min.js`, for
  interactive 3D visuals (e.g. a rotating 3D bar chart) with `OrbitControls`
  for camera interaction. `THREE.BufferGeometryUtils` is available for
  authors who build custom geometry.
- **Size:** 758.1 KB (192.9 KB gzip). No `eval`/`new Function`/`new Worker`/
  `importScripts`. Three `fetch(` hits, all inside loader classes
  (`ImageBitmapLoader`, `FileLoader`, texture loaders) that the entry file
  does not export and no Agnes recipe constructs — procedural geometry only,
  no external asset loading.
- **To upgrade:** bump `THREE_VER` in `scripts/vendor/three/build.sh`, run
  it, commit the output.

## katex.min.js / katex-auto-render.min.js / katex.min.css

- **Project:** [KaTeX](https://katex.org) — LaTeX math typesetting, core +
  the `auto-render` contrib extension
- **Version:** 0.18.9 (>= 0.16.21 — the fix for
  [GHSA-cg87-wmx4-v546](https://github.com/advisories/GHSA-cg87-wmx4-v546),
  XSS via a crafted TeX macro expanding into raw HTML when `trust` is
  enabled; Agnes never sets `trust: true` — see below)
- **License:** MIT
- **Source:** `scripts/vendor/katex/build.sh` downloads
  `katex@0.18.9`'s `dist/katex.min.js` and `dist/contrib/auto-render.min.js`
  verbatim, and **rewrites** `dist/katex.min.css`: the artifacts reader
  host's CSP is `font-src data:` only (no `https:`), so the stock
  stylesheet's `@font-face src: url(fonts/*.woff2) format("woff2"),
  url(fonts/*.woff) …, url(fonts/*.ttf) …` cannot load a single glyph as
  shipped. The script inlines each of the 20 `@font-face` rules' `.woff2`
  file as a `data:font/woff2;base64,...` URI and drops the `woff`/`truetype`
  fallback sources (nothing under `font-src: data:` could reach them
  anyway).
- **Used in:** Artifacts, via `GET /_static/katex.min.js` +
  `GET /_static/katex-auto-render.min.js` + `GET /_static/katex.min.css`, for
  authored math formulas. The skill instructs `trust: false` (KaTeX's
  default) always — `trust: true` is what the CVE above needs, and no
  Agnes recipe passes untrusted TeX through it regardless.
- **Size:** JS 266.4 KB (74.1 KB gzip), auto-render 3.4 KB (1.5 KB gzip),
  CSS (fonts inlined) 360.5 KB (259.7 KB gzip — the base64 fonts dominate
  and don't compress much further). No `eval`, no `new Worker`/
  `importScripts`, no `XMLHttpRequest`. 28 `.fetch(` hits in `katex.min.js`
  are all calls to KaTeX's own `Lexer.fetch()` **parser** method (pulls the
  next token off the input stream) — an unrelated, coincidentally-named
  method, not the network Fetch API; confirmed by reading the call sites.
- **Regenerating:** `bash scripts/vendor/katex/build.sh`.

## cytoscape.min.js

- **Project:** [Cytoscape.js](https://js.cytoscape.org) — graph/network visualization, core only
- **Version:** 3.34.3
- **License:** MIT
- **Source:** https://cdn.jsdelivr.net/npm/cytoscape@3.34.3/dist/cytoscape.min.js
- **Used in:** Artifacts, via `GET /_static/cytoscape.min.js`, for node-link
  network diagrams. UMD build (`window.cytoscape`).
- **Size:** 425.3 KB (133.3 KB gzip). No `eval`/`new Function`/`new Worker`/
  `importScripts`/`fetch`/`XMLHttpRequest` hits.

## anime.umd.min.js

- **Project:** [anime.js](https://animejs.com) — animation engine
- **Version:** 4.5.0
- **License:** MIT
- **Source:** https://cdn.jsdelivr.net/npm/animejs@4.5.0/dist/bundles/anime.umd.min.js
- **Used in:** Artifacts, via `GET /_static/anime.umd.min.js`, for reveal/
  transition animation on authored content. UMD build (`globalThis.anime`).
- **Size:** 115.3 KB (39.6 KB gzip). No `eval`/`new Function`/`new Worker`/
  `importScripts`/`fetch`/`XMLHttpRequest` hits.

## rough.min.js

- **Project:** [Rough.js](https://roughjs.com) — hand-drawn/sketchy SVG and canvas rendering
- **Version:** 4.6.6
- **License:** MIT
- **Source:** https://cdn.jsdelivr.net/npm/roughjs@4.6.6/bundled/rough.js
- **Used in:** Artifacts, via `GET /_static/rough.min.js`, for sketch-style
  illustrations. UMD build (`window.rough`).
- **Size:** 27.1 KB (8.7 KB gzip). No `eval`/`new Function`/`new Worker`/
  `importScripts`/`fetch`/`XMLHttpRequest` hits.

## html-to-image.min.js

- **Project:** [html-to-image](https://github.com/bubkoo/html-to-image) — DOM-to-image renderer (SVG `<foreignObject>`, so the browser itself paints modern CSS)
- **Version:** 1.11.11
- **License:** MIT
- **Source:** https://cdnjs.cloudflare.com/ajax/libs/html-to-image/1.11.11/html-to-image.min.js
- **Used in:** `app/web/static/js/issue_report.js` (the "Report a problem"
  dialog's optional screenshot). Lazy-loaded — only fetched the first time a
  report is filed with the screenshot checkbox on, via
  `window._agHtmlToImageUrl` (stamped in `_app_scripts.html`, same
  cache-buster pattern as `_agMermaidUrl`), same reasoning as mermaid.min.js
  below: a caller who never attaches a screenshot never downloads it.
  Chosen over html2canvas: the paper skin's `color-mix()` colors come back
  from `getComputedStyle` as `color(srgb …)`, which html2canvas 1.4.1 cannot
  parse ("unsupported color function"), so it failed on every page.

## lucide-sprite.svg

- **Project:** [Lucide](https://lucide.dev) — icon set
- **Version:** icon bodies from `@iconify-json/lucide` 1.2.118
- **License:** ISC (https://github.com/lucide-icons/lucide/blob/main/LICENSE)
- **Source:** generated — a curated subset of Lucide as one SVG sprite
  (`<symbol id="<lucide-name>">` per icon). The canonical name list lives in
  `src/chat_icons.py`; `tests/test_chat_icons.py` fails if the sprite and the
  list drift.
- **Used in:** injected inline into every page by
  `app/web/static/js/icon_sprite.js` (external-document `<use>` only works in
  Safari 17.1+), then referenced same-document by
  `app/web/static/js/chat_icons.js` (chat tool-card status icons and the
  model-facing `icon:<name>` inline vocabulary, #1503) and the
  `ds.icon(name)` macro in `app/web/templates/_components.html`.
- **Regenerating** (after editing `src/chat_icons.py`): download
  `https://cdn.jsdelivr.net/npm/@iconify-json/lucide@<VER>/icons.json`, then
  for every name in `ALL_ICON_NAMES` emit
  `<symbol id="<name>" viewBox="0 0 24 24"><body></symbol>` into the sprite
  (resolve iconify aliases via `aliases[name].parent`).

## Updating

To refresh a vendored asset:

```bash
cd app/web/static/vendor
curl -sSL -o marked.min.js  https://cdn.jsdelivr.net/npm/marked@<VER>/marked.min.js
curl -sSL -o highlight.min.js  https://cdnjs.cloudflare.com/ajax/libs/highlight.js/<VER>/highlight.min.js
curl -sSL -o highlight.min.css https://cdnjs.cloudflare.com/ajax/libs/highlight.js/<VER>/styles/github.min.css
curl -sSL -o mermaid.min.js https://cdn.jsdelivr.net/npm/mermaid@<VER>/dist/mermaid.min.js
curl -sSL -o html-to-image.min.js https://cdnjs.cloudflare.com/ajax/libs/html-to-image/<VER>/html-to-image.min.js
curl -sSL -o chart.umd.min.js https://cdn.jsdelivr.net/npm/chart.js@<VER>/dist/chart.umd.min.js
curl -sSL -o echarts.min.js https://cdn.jsdelivr.net/npm/echarts@<VER>/dist/echarts.min.js
curl -sSL -o d3.min.js https://cdn.jsdelivr.net/npm/d3@<VER>/dist/d3.min.js
curl -sSL -o topojson-client.min.js https://cdn.jsdelivr.net/npm/topojson-client@<VER>/dist/topojson-client.min.js
curl -sSL -o tabulator.min.js https://cdn.jsdelivr.net/npm/tabulator-tables@<VER>/dist/js/tabulator.min.js
curl -sSL -o tabulator.min.css https://cdn.jsdelivr.net/npm/tabulator-tables@<VER>/dist/css/tabulator.min.css
curl -sSL -o cytoscape.min.js https://cdn.jsdelivr.net/npm/cytoscape@<VER>/dist/cytoscape.min.js
curl -sSL -o anime.umd.min.js https://cdn.jsdelivr.net/npm/animejs@<VER>/dist/bundles/anime.umd.min.js
curl -sSL -o rough.min.js https://cdn.jsdelivr.net/npm/roughjs@<VER>/bundled/rough.js
```

Three assets are **built**, not downloaded verbatim — run their own scripts instead:

```bash
bash scripts/vendor/world-atlas/build.sh   # world-countries-110m.js
bash scripts/vendor/three/build.sh         # three.iife.min.js (no upstream UMD build)
bash scripts/vendor/katex/build.sh         # katex.min.js / katex-auto-render.min.js / katex.min.css (fonts inlined)
```

Then update the version numbers above in the same commit.

## codemirror.min.js

- **Project:** [CodeMirror 6](https://codemirror.net/) — code editor component
- **Version:** pinned exactly, all 21 packages in the closure — the six the
  bundle entry imports (`@codemirror/state` 6.7.5, `@codemirror/view`
  6.43.12, `@codemirror/commands` 6.11.1, `@codemirror/language` 6.12.4,
  `@codemirror/lang-markdown` 6.5.2, `@lezer/highlight` 1.2.3) **and every
  transitive one** (`@codemirror/autocomplete`, `lang-css`, `lang-html`,
  `lang-javascript`, `lint`; `@lezer/common`, `css`, `html`, `javascript`,
  `lr`, `markdown`; `@marijn/find-cluster-break`, `crelt`, `style-mod`,
  `w3c-keyname`). The transitive ones are pinned because `npm install` with
  no lockfile resolves anything it is not given exactly through a `^` range,
  which would leave the bundle free to change under a recipe that claims to
  reproduce it. `build.sh` fails if npm installs a package the list does not
  name.
- **License:** MIT (every package above)
- **Source:** **built, not downloaded** — `scripts/vendor/codemirror/build.sh`,
  which pins every version exactly, bundles
  `scripts/vendor/codemirror/entry.mjs` with esbuild 0.28.2 and writes this
  file. That script is the provenance the other entries here keep a CDN URL
  for, and it is the only one: a page fetching CodeMirror at runtime would
  break the egress-restricted hosts `docs/on-prem-deployment.md` supports.
  `tests/test_issue_comment_editor.py` pins this file's SHA-256 always, and
  re-runs the script and compares byte for byte when
  `AGNES_VERIFY_VENDOR_BUNDLE=1` — opt-in, because a committed bundle exists
  precisely so that no build step sits on anyone's CI or deploy path.
- **Used in:** `app/web/static/js/issue_editor.js` (the reply box on
  `/me/issues` and `/admin/issues`). Lazy-loaded — only fetched the first
  time a report drawer is opened, via `window._agCodeMirrorUrl` (stamped in
  `_app_scripts.html`, same cache-buster pattern as `_agMermaidUrl`), same
  reasoning as mermaid.min.js: a reader who only looks at the list never
  downloads it.
- **To upgrade:** bump the pins in `build.sh`, run it, and update
  `scripts/vendor/codemirror/bundle.sha256` with the new digest. Nothing else
  changes, and nothing is installed anywhere else.
