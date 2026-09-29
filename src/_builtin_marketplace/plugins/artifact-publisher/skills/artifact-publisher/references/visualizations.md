# Visualizations in an Artifact

Every library below is vendored on the Agnes server and served only from
the reader host at `/_static/<file>`. The page's Content Security Policy
blocks every other host: a `<script src="https://…">`, an external
stylesheet, or a `fetch()`/`XMLHttpRequest` to anywhere but the reader host
fails, and there is no way around it.

What the policy allows, in short: inline scripts and styles, and scripts,
styles, fonts and network calls to the reader host's own origin (use only
the documented `/_static/` files and live-data routes there); images and
media only as `data:`/`blob:`; no workers, no frames, no form submission,
no storage (the document has an opaque origin). The policy does not stop
every way data could leave a page — popups and navigation are possible —
which is why pages with per-reader live data get an extra security review
(`artifact-live-data`).

## Rules that apply to every library on this page

- **Load libraries by reference, never inline a copy.** Always
  `<script src="/_static/<name>">` and `<link rel="stylesheet"
  href="/_static/<name>.css">`. The files are up to 3.5 MB each; pasting one
  into the page makes every version that much larger and can hit the size
  limit, for no benefit. Only your own code goes inline.
- **Never a CDN URL.** It will not load; the page just breaks for readers.
- **Data inline, not fetched.** Embed the numbers as a JS literal (or use
  `Agnes.data` from the `artifact-live-data` skill for a refreshing panel).
  Never point a library at a network URL for data.
- **No storage.** `localStorage`/`sessionStorage`/cookies throw or do
  nothing. Never enable a library's persistence or cache feature.
- **Colors from the design system, not literals.** Read `--ds-chart-1`
  through `--ds-chart-N` (`getComputedStyle(document.documentElement)
  .getPropertyValue('--ds-chart-1')`) or, in a design-system starter that
  uses Chart.js, `window.DS_PALETTE` (already resolved for light/dark).
  Keep a hex fallback for pages without a design system.
- **Respect the visitor's preferences.** Check
  `matchMedia('(prefers-color-scheme: dark)')` for palette/theme choice and
  `matchMedia('(prefers-reduced-motion: reduce)')` before starting any
  animation, camera auto-rotate, or transition — skip or shorten it when
  reduced motion is requested.
- **Canvas/WebGL needs a text fallback.** A `<canvas>` chart or a Three.js
  scene is invisible to a screen reader and to the Markdown conversion of
  the page. Give it an accessible name (`aria-label` or a visually-hidden
  heading), put the underlying numbers in an adjacent `<table>`, and send
  them in `markdown_source` too.
- **Bind charts and cards to their query (Ask Agnes).** A reader can click
  a chart or drag a box in the companion page and send it with a question;
  the server resolves the rows itself, but only from a bound name. Put
  `data-agnes-query="<query name>"` on every chart canvas/container, KPI
  card and table that shows live data, and `data-agnes-key="<row key>"` on
  anything that shows one row (a card, a `<tr>`, an SVG bar's `<g>`) — or
  call `Agnes.bind(el, name, key?)` when the live-data helper is loaded.
  Chart.js and cartesian ECharts charts name the clicked bar on their own;
  a hand-rolled SVG needs the key on each bar's group.
- **WebGL: keep the drawing buffer.** The companion page captures a chart
  as a PNG from the canvas; a WebGL context created without
  `preserveDrawingBuffer: true` (Three.js's default) reads back blank and
  the reader gets "image unavailable". Pass `{ preserveDrawingBuffer: true }`
  to the renderer/context when the scene is something a reader might ask
  about. Inline SVG (d3, class-styled) captures as is; `<use>` sprites and
  web fonts are fine (fonts render in the system fallback in the capture).
  The capture REBUILDS an SVG from plain shapes and text with their
  computed colours and fonts: `<image>`, `<use>`, `<foreignObject>`,
  `<style>` rules, links and any `url(…)` reference are left out, so a
  chart that depends on them captures without those parts. Draw bars,
  lines and labels as `<rect>`/`<path>`/`<text>` for a faithful capture.
- **Verify after publishing.** Open the published link and confirm the
  visualization rendered with no CSP error in the browser console — a wrong
  `/_static/` name or a stray `https://` URL fails silently for the author
  and visibly for every reader.

## Chart.js — standard business charts

Bar, line, pie, scatter: the default choice for "chart the numbers", inside
Chart.js's canvas-based rendering.

```html
<canvas id="chart" role="img" aria-label="Monthly revenue"></canvas>
<script src="/_static/chart.umd.min.js"></script>
<script>
  const palette = getComputedStyle(document.documentElement);
  const c1 = palette.getPropertyValue('--ds-chart-1').trim() || '#4f46e5';
  new Chart(document.getElementById('chart'), {
    type: 'bar',
    data: {
      labels: ['Jan', 'Feb', 'Mar'],
      datasets: [{ label: 'Revenue ($k)', data: [120, 150, 170], backgroundColor: c1 }],
    },
    options: { responsive: true },
  });
</script>
```

In a design-system starter whose bundle uses Chart.js, the starter already
loads Chart.js and sets `window.DS_PALETTE` — but in a script AFTER the
body, so your inline code in the body runs first. Do not add a second
`<script src>`; create the charts from a top-level `DOMContentLoaded`
handler and take colours from `window.DS_PALETTE` there:

```html
<canvas id="chart" role="img" aria-label="Monthly revenue"></canvas>
<script>
  document.addEventListener('DOMContentLoaded', () => {
    const palette = window.DS_PALETTE || ['#4f46e5'];
    new Chart(document.getElementById('chart'), {
      type: 'bar',
      data: { labels: ['Jan', 'Feb', 'Mar'], datasets: [{ label: 'Revenue ($k)', data: [120, 150, 170], backgroundColor: palette[0] }] },
    });
  });
</script>
```

## Apache ECharts — rich, interactive dashboards

Use when Chart.js's chart types aren't enough: multi-axis dashboards,
`dataZoom` (pan/zoom a time series), heatmaps, treemaps, sunbursts, or a
choropleth map (paired with the offline world topology below).

```html
<div id="dash" style="width:100%;height:420px" role="img" aria-label="Sales dashboard"></div>
<script src="/_static/echarts.min.js"></script>
<script>
  const chart = echarts.init(document.getElementById('dash'));
  chart.setOption({
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: ['Q1', 'Q2', 'Q3', 'Q4'] },
    yAxis: { type: 'value' },
    dataZoom: [{ type: 'inside' }, { type: 'slider' }],
    series: [{ type: 'line', data: [42, 55, 61, 70], areaStyle: {} }],
  });
  window.addEventListener('resize', () => chart.resize());
</script>
```

### World choropleth (offline — no runtime map fetch)

`world-countries-110m.js` vendors the 1:110m country topology as a global
(`window.AGNES_WORLD_110M`, TopoJSON) because an artifact cannot fetch map
files: `connect-src` refuses every host but the reader host, and the reader
host serves no map JSON, so ECharts' usual `fetch('/countries.json')`
map-loading pattern has nothing to load.
Convert it once with `topojson-client` and register it:

```html
<script src="/_static/topojson-client.min.js"></script>
<script src="/_static/world-countries-110m.js"></script>
<script src="/_static/echarts.min.js"></script>
<script>
  const geo = topojson.feature(AGNES_WORLD_110M, AGNES_WORLD_110M.objects.countries);
  echarts.registerMap('world', geo);
  const chart = echarts.init(document.getElementById('dash'));
  chart.setOption({
    series: [{ type: 'map', map: 'world', data: [{ name: 'France', value: 42 }] }],
  });
</script>
```

## D3 — bespoke visualizations

Use when neither chart library's chart types fit — a custom force-directed
layout, a hand-built axis/scale combination, or a `d3.geoPath` map (also
using `AGNES_WORLD_110M` + `topojson-client`, same reasoning as above).

```html
<svg id="map" viewBox="0 0 960 500" role="img" aria-label="World map"></svg>
<script src="/_static/d3.min.js"></script>
<script src="/_static/topojson-client.min.js"></script>
<script src="/_static/world-countries-110m.js"></script>
<script>
  const svg = d3.select('#map');
  const projection = d3.geoNaturalEarth1().fitSize([960, 500], { type: 'Sphere' });
  const path = d3.geoPath(projection);
  const geo = topojson.feature(AGNES_WORLD_110M, AGNES_WORLD_110M.objects.countries);
  svg.selectAll('path').data(geo.features).join('path')
    .attr('d', path)
    .attr('fill', getComputedStyle(document.documentElement).getPropertyValue('--ds-chart-1') || '#4f46e5')
    .attr('stroke', 'var(--ds-border, #ccc)');
</script>
```

**Never use `d3.csvParse` / `d3.tsvParse`, even with a row accessor** —
both build their row converter with generated code, which this CSP (no
`'unsafe-eval'`) blocks. Embed the data as JSON instead, or parse with
`d3.csvParseRows` / `d3.tsvParseRows` and map the arrays to objects
yourself.

## Tabulator — data tables

Sortable, filterable, paginated grids for tabular data too large or
interactive for a plain HTML table.

```html
<div id="grid"></div>
<link rel="stylesheet" href="/_static/tabulator.min.css">
<script src="/_static/tabulator.min.js"></script>
<script>
  new Tabulator('#grid', {
    data: [ { name: 'Alice', revenue: 1200 }, { name: 'Bob', revenue: 980 } ], // inline only, never ajaxURL
    paginationMode: 'local',
    layout: 'fitColumns',
    columns: [
      { title: 'Name', field: 'name' },
      { title: 'Revenue', field: 'revenue', sorter: 'number' },
    ],
  });
</script>
```

Never set `ajaxURL` or a remote-filter/sort/pagination mode (`connect-src`
refuses every host but the reader host, and Tabulator has nothing to call
there), and never enable a
persistence module — there is no storage in the sandbox.

## Three.js — 3D visuals

Use sparingly, for content that is genuinely three-dimensional (a rotating
3D bar chart, a simple scene) — not as a substitute for a 2D chart. Ships as
`window.THREE` with `OrbitControls` for camera interaction and
`THREE.BufferGeometryUtils`; no loaders that need the network, no
DRACO/KTX2 decoders, no Worker.

```html
<canvas id="scene" role="img" aria-label="3D bar chart of quarterly revenue"></canvas>
<script src="/_static/three.iife.min.js"></script>
<script>
  const canvas = document.getElementById('scene');
  canvas.style.cssText = 'width:100%;height:360px;display:block';
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(50, 1, 0.1, 100);
  camera.position.set(4, 4, 6);
  // The drawing buffer defaults to 300x150: size it to the laid-out canvas,
  // and again whenever the layout changes.
  function resize() {
    renderer.setSize(canvas.clientWidth, canvas.clientHeight, false);
    camera.aspect = canvas.clientWidth / canvas.clientHeight;
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(canvas);
  resize();
  const controls = new THREE.OrbitControls(camera, renderer.domElement);
  const values = [42, 55, 61, 70];
  values.forEach((v, i) => {
    const bar = new THREE.Mesh(
      new THREE.BoxGeometry(0.6, v / 20, 0.6),
      new THREE.MeshStandardMaterial({ color: 0x4f46e5 }),
    );
    bar.position.set(i * 1.2 - 1.8, v / 40, 0);
    scene.add(bar);
  });
  scene.add(new THREE.AmbientLight(0xffffff, 0.6), new THREE.DirectionalLight(0xffffff, 0.8));
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
  (function animate() {
    requestAnimationFrame(animate);
    controls.update();
    renderer.render(scene, camera);
  })();
  if (!reduceMotion) { /* enable any auto-rotation only here */ }
</script>
```

Always pair the canvas with an adjacent `<table>` of the same numbers — a 3D
scene has no text content a reader or `/raw` extraction can recover.

## KaTeX — math formulas

`trust: false` (the default) always — never pass `trust: true`; it is what
[GHSA-cg87-wmx4-v546](https://github.com/advisories/GHSA-cg87-wmx4-v546)
needs to turn a crafted macro into raw HTML, and no Agnes artifact should run
untrusted TeX through it regardless of that fix being in the vendored
version.

```html
<link rel="stylesheet" href="/_static/katex.min.css">
<p id="formula"></p>
<script src="/_static/katex.min.js"></script>
<script src="/_static/katex-auto-render.min.js"></script>
<script>
  katex.render("E = mc^2", document.getElementById('formula'), { trust: false });
  // Or auto-render the whole document. The defaults recognise $$...$$ and \(...\)
  // only; list $...$ explicitly (after $$) to support single-dollar math:
  // renderMathInElement(document.body, { trust: false, delimiters: [
  //   { left: '$$', right: '$$', display: true },
  //   { left: '$', right: '$', display: false },
  //   { left: '\\(', right: '\\)', display: false },
  // ] });
</script>
```

## Cytoscape.js — network / graph diagrams

Node-link diagrams — dependency graphs, org charts, relationship maps —
where Mermaid's flowchart syntax is too constrained.

```html
<div id="cy" style="width:100%;height:400px" role="img" aria-label="Service dependency graph"></div>
<script src="/_static/cytoscape.min.js"></script>
<script>
  // Cytoscape parses colours itself and does not understand `var(...)`:
  // resolve the design-system tokens to concrete values first.
  const css = getComputedStyle(document.documentElement);
  const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  cytoscape({
    container: document.getElementById('cy'),
    elements: [
      { data: { id: 'api' } }, { data: { id: 'db' } },
      { data: { id: 'e1', source: 'api', target: 'db' } },
    ],
    style: [
      { selector: 'node', style: { 'background-color': token('--ds-chart-1', '#4f46e5'), label: 'data(id)' } },
      { selector: 'edge', style: { 'line-color': token('--ds-border', '#999') } },
    ],
    layout: { name: 'breadthfirst' },
  });
</script>
```

## anime.js — reveal / transition animation

Use for a subtle entrance animation on a section, not for conveying data.
Respect `prefers-reduced-motion` — skip entirely when it's set.

```html
<div class="card" id="reveal">…</div>
<script src="/_static/anime.umd.min.js"></script>
<script>
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
    // anime.js v4: the global is a namespace object, not a function.
    anime.animate('#reveal', { opacity: [0, 1], translateY: [12, 0], duration: 400, ease: 'outQuad' });
  }
</script>
```

## Rough.js — sketch-style illustrations

Hand-drawn-looking shapes for an illustration or schematic that wants a
sketchy, informal look rather than precise geometry.

```html
<svg id="sketch" width="300" height="150"></svg>
<script src="/_static/rough.min.js"></script>
<script>
  const rc = rough.svg(document.getElementById('sketch'));
  document.getElementById('sketch').appendChild(
    rc.rectangle(10, 10, 200, 100, { stroke: 'var(--ds-chart-1, #4f46e5)', roughness: 2 }),
  );
</script>
```

## Mermaid — diagrams from text

In a Markdown artifact, write fenced ` ```mermaid ` blocks and Agnes's own
template renders them — no script to write. In an HTML artifact, load
`/_static/mermaid.min.js` as a classic script (not `type="module"`), put the
diagram in `<pre class="mermaid">…</pre>`, and call
`mermaid.initialize({ startOnLoad: true })`. A design-system starter whose
bundle uses Mermaid already does this.

## When none of these fit

- **Hand-written inline SVG** for a simple illustration or schematic: no
  library needed, fully accessible as markup, and trivially themeable with
  `--ds-*` custom properties.
- **A plain HTML `<table>` styled with `--ds-*` tokens** is usually the right
  answer for tabular data that doesn't need sorting/filtering — simpler than
  reaching for Tabulator.
- **Fonts.** Prefer the bundled families:
  `<link rel="stylesheet" href="/_static/fonts/fonts.css">` gives Archivo,
  Crimson Pro, IBM Plex Mono, IBM Plex Sans, Inter, JetBrains Mono,
  Manrope, Nunito and Source Serif 4, served from the reader host. Any
  other font must be embedded as a `data:` URI `@font-face`. A Google Fonts
  `<link>` (which a design-system bundle may list) does NOT load — the
  policy refuses external stylesheets — so the font stack's fallback
  family is used instead.
- **Images** as `data:` URIs (or `blob:` URLs you create in script);
  `img-src` accepts nothing else, not even the reader host.
