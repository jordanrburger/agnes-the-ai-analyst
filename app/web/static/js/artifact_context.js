(function () {
  "use strict";

  var root = document.getElementById("pd-context-panel");
  if (!root) return;

  var NODE_TYPES = {
    artifact: { shape: "ellipse", color: "--ds-text-primary", label: "Artifact" },
    decision: { shape: "diamond", color: "--ds-accent-info-ink", label: "Decision", outcomes: { accepted: "--ds-accent-success-ink", rejected: "--ds-accent-danger-ink", deferred: "--ds-accent-warn-ink" } },
  };
  var FALLBACK_TYPE = { shape: "ellipse", color: "--ds-text-muted", label: "Item" };
  var EDGE_KINDS = {
    related: { style: "solid", arrow: "none", label: "Related" },
    reference: { style: "solid", arrow: "triangle", label: "References" },
    decision: { style: "dotted", arrow: "none", label: "Decision" },
    supersedes: { style: "dashed", arrow: "triangle", label: "Supersedes" },
  };
  var LAYOUT_KEY = "agnes.artifact.connections.layout";
  var FIT_PADDING = 48;
  var FIT_MAX_ZOOM = 1.3;

  var id = root.getAttribute("data-artifact-id");
  var contextUrl = root.getAttribute("data-context-url");
  var scriptUrl = root.getAttribute("data-cytoscape-url");
  var canvas = document.getElementById("pd-context-canvas");
  var stageEl = document.getElementById("pd-context-stage");
  var emptyEl = document.getElementById("pd-context-empty");
  var statusEl = document.getElementById("pd-context-status");
  var panelEl = document.getElementById("pd-context-side");
  var cy = null;
  var ringsOn = false;
  var started = false;
  var picked = null;
  var counts = null;
  var edgeKinds = [];

  function rememberedLayout() {
    try {
      var v = window.localStorage.getItem(LAYOUT_KEY);
      return v === "rings" || v === "force" ? v : null;
    } catch (e) {
      return null;
    }
  }

  function rememberLayout(rings) {
    try {
      window.localStorage.setItem(LAYOUT_KEY, rings ? "rings" : "force");
    } catch (e) {
      return;
    }
  }

  function token(name) {
    return getComputedStyle(root).getPropertyValue(name).trim();
  }

  function typeOf(d) {
    return NODE_TYPES[d.type] || FALLBACK_TYPE;
  }

  function colorVar(d) {
    var t = typeOf(d);
    if (t.outcomes && d.outcome && t.outcomes[d.outcome] && !d.superseded) return t.outcomes[d.outcome];
    return t.color;
  }

  function typeCaption(d) {
    if (d.type === "decision") {
      var outcome = d.outcome ? d.outcome.charAt(0).toUpperCase() + d.outcome.slice(1) : "Decision";
      return d.superseded ? "Decision · " + outcome + " · superseded" : "Decision · " + outcome;
    }
    if (d.isCenter) return "This artifact";
    var status = d.status === "final" ? "Final" : d.status === "draft" ? "Draft" : d.status || "";
    return status ? "Artifact · " + status : "Artifact";
  }

  function loadScript() {
    if (window.cytoscape) return Promise.resolve();
    return new Promise(function (resolve, reject) {
      var tag = document.createElement("script");
      tag.src = scriptUrl;
      tag.onload = resolve;
      tag.onerror = reject;
      document.head.appendChild(tag);
    });
  }

  function stylesheet() {
    var text = token("--ds-text-primary");
    var muted = token("--ds-text-muted");
    var card = token("--ds-surface");
    var accent = token("--ds-primary");
    var sheet = [
      {
        selector: "node",
        style: {
          label: "data(label)",
          color: text,
          "font-size": 11,
          "font-family": token("--ds-font"),
          "text-wrap": "wrap",
          "text-max-width": 140,
          "text-valign": "bottom",
          "text-halign": "center",
          "text-margin-y": 6,
          "text-outline-color": card,
          "text-outline-width": 3,
          "min-zoomed-font-size": 6,
          "background-color": token(FALLBACK_TYPE.color),
          shape: FALLBACK_TYPE.shape,
          "border-width": 2,
          "border-color": text,
          width: 18,
          height: 18,
        },
      },
    ];
    Object.keys(NODE_TYPES).forEach(function (name) {
      var t = NODE_TYPES[name];
      sheet.push({ selector: 'node[type = "' + name + '"]', style: { shape: t.shape, "background-color": token(t.color) } });
      Object.keys(t.outcomes || {}).forEach(function (outcome) {
        sheet.push({ selector: 'node[type = "' + name + '"][outcome = "' + outcome + '"]', style: { "background-color": token(t.outcomes[outcome]) } });
      });
    });
    sheet.push({ selector: 'node[type = "decision"]', style: { width: 22, height: 22 } });
    sheet.push({ selector: "node[?isDraft]", style: { "background-opacity": 0, "border-style": "dashed", "border-width": 2, "border-color": token("--ds-text-secondary") } });
    sheet.push({ selector: "node[?superseded]", style: { "background-color": muted, "background-opacity": 0.35, "border-color": muted, color: muted } });
    sheet.push({ selector: "node[?isCenter]", style: { shape: "round-rectangle", width: 26, height: 26, "background-color": accent, "background-opacity": 1, "font-weight": "bold", "font-size": 12 } });
    sheet.push({ selector: "edge", style: { width: 1, "line-color": muted, "target-arrow-color": muted, "arrow-scale": 0.8, "curve-style": "bezier", opacity: 0.8 } });
    Object.keys(EDGE_KINDS).forEach(function (name) {
      var k = EDGE_KINDS[name];
      sheet.push({ selector: 'edge[kind = "' + name + '"]', style: { "line-style": k.style, "target-arrow-shape": k.arrow } });
    });
    sheet.push({ selector: "node.picked", style: { "border-width": 3 } });
    sheet.push({ selector: "node.hot", style: { "border-width": 4, "border-color": accent } });
    sheet.push({ selector: "edge.lit", style: { width: 1.75, "line-color": accent, "target-arrow-color": accent, opacity: 1 } });
    sheet.push({ selector: ".faded", style: { opacity: 0.15 } });
    return sheet;
  }

  function layoutOptions() {
    var n = counts ? counts.artifacts + counts.decisions : 0;
    if (ringsOn) {
      return {
        name: "concentric",
        padding: FIT_PADDING,
        animate: false,
        fit: false,
        minNodeSpacing: canvas.clientWidth < 520 ? 60 : 90,
        concentric: function (node) { return node.data("isCenter") ? 3 : node.data("type") === "decision" ? 1 : 2; },
        levelWidth: function () { return 1; },
      };
    }
    return {
      name: "cose",
      padding: FIT_PADDING,
      animate: false,
      fit: false,
      randomize: true,
      numIter: 2500,
      nodeRepulsion: function () { return 150000 + n * 20000; },
      idealEdgeLength: function () { return 110 + n * 6; },
      edgeElasticity: function () { return 60; },
      gravity: 0.4,
      nodeOverlap: 80,
      componentSpacing: 140,
    };
  }

  function fitView() {
    if (!cy) return;
    cy.resize();
    cy.fit(undefined, FIT_PADDING);
    if (cy.zoom() > FIT_MAX_ZOOM) cy.zoom(FIT_MAX_ZOOM);
    var box = cy.elements().boundingBox({ includeLabels: true });
    var zoom = cy.zoom();
    cy.pan({
      x: cy.width() / 2 - ((box.x1 + box.x2) / 2) * zoom,
      y: cy.height() / 2 - ((box.y1 + box.y2) / 2) * zoom,
    });
  }

  function runLayout() {
    var layout = cy.layout(layoutOptions());
    layout.one("layoutstop", fitView);
    layout.run();
  }

  function say(message) {
    statusEl.textContent = message || "";
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function mark(colorName, modifiers) {
    var m = el("span", "pd-context__mark" + (modifiers || []).map(function (x) { return " pd-context__mark--" + x; }).join(""));
    if ((modifiers || []).indexOf("draft") < 0) m.style.background = "var(" + colorName + ")";
    return m;
  }

  function markFor(d) {
    var mods = [];
    if (d.type === "decision") mods.push("diamond");
    else if (d.isCenter) mods.push("square");
    if (d.isDraft) mods.push("draft");
    if (d.superseded) mods.push("muted");
    return mark(colorVar(d), mods);
  }

  function revealDecision(decisionId) {
    var section = document.getElementById("pd-decisions");
    if (!section) return;
    var toggle = section.querySelector("[data-section-toggle]");
    if (section.classList.contains("is-collapsed") && toggle) toggle.click();
    var row = section.querySelector('.pd-decision[data-decision-id="' + decisionId + '"]') || section;
    var details = row.querySelector("details");
    if (details) details.open = true;
    row.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function pluralise(n, one, many) {
    return n + " " + (n === 1 ? one : many);
  }

  function segmented() {
    var seg = el("div", "pd-context__seg");
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", "Layout");
    [["Force", false], ["Rings", true]].forEach(function (opt) {
      var b = el("button", null, opt[0]);
      b.type = "button";
      b.setAttribute("aria-pressed", ringsOn === opt[1] ? "true" : "false");
      b.addEventListener("click", function () {
        if (ringsOn === opt[1]) return;
        ringsOn = opt[1];
        rememberLayout(ringsOn);
        renderSide();
        if (cy) runLayout();
      });
      seg.appendChild(b);
    });
    return seg;
  }

  function selectionBlock(node) {
    var d = node.data();
    var block = el("div", "pd-context__sel");
    var type = el("span", "pd-context__type", typeCaption(d));
    type.style.color = "var(" + colorVar(d) + ")";
    block.appendChild(type);
    block.appendChild(el("strong", "pd-context__title", d.title));
    var action;
    if (d.type === "decision") {
      action = el("button", "btn btn-secondary btn-sm", "Show in Decisions");
      action.type = "button";
      action.addEventListener("click", function () { revealDecision(d.id); });
    } else if (!d.isCenter) {
      action = el("a", "btn btn-secondary btn-sm", "Open artifact \u2192");
      action.href = "/artifacts/" + encodeURIComponent(d.id);
    }
    if (action) block.appendChild(action);
    return block;
  }

  var NEIGHBOUR_LIMIT = 8;
  var expanded = false;

  function neighbourRow(n) {
    var d = n.data();
    var li = el("li", "pd-context__neighbour");
    var dot = el("button", "pd-context__dot");
    dot.type = "button";
    dot.setAttribute("aria-label", "Select " + d.title + " on the map");
    dot.appendChild(markFor(d));
    dot.addEventListener("click", function () { pick(n); });
    li.appendChild(dot);
    var label;
    if (d.type === "decision") {
      label = el("button", "pd-context__neighbour-link", d.title);
      label.type = "button";
      label.addEventListener("click", function () { revealDecision(d.id); });
    } else {
      label = el("a", "pd-context__neighbour-link", d.title);
      label.href = "/artifacts/" + encodeURIComponent(d.id);
    }
    label.title = d.title;
    li.appendChild(label);
    function lit(on) { n.toggleClass("hot", on); }
    li.addEventListener("mouseenter", function () { lit(true); });
    li.addEventListener("mouseleave", function () { lit(false); });
    li.addEventListener("focusin", function () { lit(true); });
    li.addEventListener("focusout", function () { lit(false); });
    return li;
  }

  function neighbourBlock(node) {
    var wrap = el("div");
    var others = node.neighborhood("node").toArray();
    var groups = [
      ["Artifacts", others.filter(function (n) { return n.data("type") !== "decision"; })],
      ["Decisions", others.filter(function (n) { return n.data("type") === "decision"; })],
    ];
    var budget = expanded ? others.length : NEIGHBOUR_LIMIT;
    groups.forEach(function (g) {
      if (!g[1].length || budget <= 0) return;
      wrap.appendChild(el("p", "pd-context__head", g[0] + " · " + g[1].length));
      var list = el("ul", "pd-context__neighbours");
      g[1].slice(0, Math.max(budget, 0)).forEach(function (n) { list.appendChild(neighbourRow(n)); });
      budget -= g[1].length;
      wrap.appendChild(list);
    });
    if (!others.length) wrap.appendChild(el("p", "pd-context__legend", "No connections"));
    if (others.length > NEIGHBOUR_LIMIT) {
      var more = el("button", "pd-context__more", expanded ? "Show fewer" : "+" + (others.length - NEIGHBOUR_LIMIT) + " more");
      more.type = "button";
      more.addEventListener("click", function () {
        expanded = !expanded;
        renderSide();
      });
      wrap.appendChild(more);
    }
    return wrap;
  }

  function edgeGlyph(kind) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "pd-context__edge");
    svg.setAttribute("width", "24");
    svg.setAttribute("height", "10");
    svg.setAttribute("viewBox", "0 0 24 10");
    var line = document.createElementNS(ns, "line");
    line.setAttribute("x1", "0");
    line.setAttribute("x2", kind.arrow === "none" ? "24" : "19");
    line.setAttribute("y1", "5");
    line.setAttribute("y2", "5");
    if (kind.style === "dashed") line.setAttribute("stroke-dasharray", "4 3");
    if (kind.style === "dotted") line.setAttribute("stroke-dasharray", "1.5 2.5");
    svg.appendChild(line);
    if (kind.arrow !== "none") {
      var head = document.createElementNS(ns, "path");
      head.setAttribute("d", "M18 1.5 L24 5 L18 8.5 Z");
      svg.appendChild(head);
    }
    return svg;
  }

  function legendKey(d) {
    if (d.isCenter) return "center";
    if (d.type === "decision") return "decision:" + (d.superseded ? "superseded" : d.outcome || "");
    return "artifact:" + (d.isDraft ? "draft" : "final");
  }

  function legendLabel(d) {
    if (d.isCenter) return "This artifact";
    if (d.type === "decision") return "Decision" + (d.superseded ? " (superseded)" : d.outcome ? " · " + d.outcome : "");
    return d.isDraft ? "Artifact · draft" : "Artifact";
  }

  function legendBlock() {
    var wrap = el("div");
    wrap.appendChild(el("p", "pd-context__head", "Legend"));
    var legend = el("div", "pd-context__legend");
    function item(glyph, label) {
      var row = el("span", "pd-context__legend-item");
      row.appendChild(glyph);
      row.appendChild(el("span", null, label));
      legend.appendChild(row);
    }
    var seen = {};
    cy.nodes().forEach(function (n) {
      var d = n.data();
      if (!seen[legendKey(d)]) seen[legendKey(d)] = d;
    });
    ["center", "artifact:final", "artifact:draft", "decision:accepted", "decision:rejected", "decision:deferred", "decision:", "decision:superseded"].forEach(function (key) {
      if (seen[key]) item(markFor(seen[key]), legendLabel(seen[key]));
    });
    edgeKinds.forEach(function (name) {
      var k = EDGE_KINDS[name];
      item(edgeGlyph(k || EDGE_KINDS.related), k ? k.label : name);
    });
    wrap.appendChild(legend);
    return wrap;
  }

  function renderSide() {
    if (cy) cy.nodes().removeClass("hot");
    panelEl.textContent = "";
    panelEl.appendChild(segmented());
    if (!cy || !picked) return;
    panelEl.appendChild(selectionBlock(picked));
    panelEl.appendChild(neighbourBlock(picked));
    panelEl.appendChild(legendBlock());
    panelEl.appendChild(el("div", "pd-context__foot", pluralise(counts.artifacts, "artifact", "artifacts") + ", " + pluralise(counts.decisions, "decision", "decisions") + ", " + pluralise(counts.links, "link", "links")));
  }

  function pick(node) {
    cy.elements().removeClass("faded picked lit hot");
    cy.elements().not(node.closedNeighborhood()).addClass("faded");
    node.addClass("picked");
    node.connectedEdges().addClass("lit");
    if (picked !== node) expanded = false;
    picked = node;
    renderSide();
  }

  function pickCenter() {
    var center = cy.nodes("[?isCenter]");
    pick(center.length ? center.first() : cy.nodes().first());
  }

  function clear() {
    if (cy) {
      cy.destroy();
      cy = null;
    }
    picked = null;
    panelEl.textContent = "";
    stageEl.hidden = true;
    emptyEl.hidden = true;
  }

  function zoomBy(factor) {
    if (!cy) return;
    cy.zoom({ level: cy.zoom() * factor, renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 } });
  }

  function onWheel(evt) {
    if (!cy || !(evt.ctrlKey || evt.metaKey)) return;
    evt.preventDefault();
    var rect = canvas.getBoundingClientRect();
    cy.zoom({ level: cy.zoom() * Math.exp(-evt.deltaY * 0.01), renderedPosition: { x: evt.clientX - rect.left, y: evt.clientY - rect.top } });
  }

  function render(data) {
    clear();
    var nodes = data.nodes || [];
    var edges = data.edges || [];
    if (nodes.length < 2 || !edges.length) {
      emptyEl.hidden = false;
      return;
    }
    var layoutChoice = rememberedLayout();
    ringsOn = layoutChoice ? layoutChoice === "rings" : nodes.length > 10;
    stageEl.hidden = false;
    var elements = nodes.map(function (n) {
      var label = n.superseded ? n.title + " (superseded)" : n.title;
      return {
        data: { id: n.id, type: n.type, title: n.title, status: n.status, outcome: n.outcome, superseded: !!n.superseded, label: label, isCenter: !!n.is_center, isDraft: n.status === "draft" },
      };
    });
    edges.forEach(function (e, i) {
      elements.push({ data: { id: "e" + i, source: e.source, target: e.target, kind: e.kind } });
    });
    counts = {
      artifacts: nodes.filter(function (n) { return n.type !== "decision"; }).length,
      decisions: nodes.filter(function (n) { return n.type === "decision"; }).length,
      links: edges.length,
    };
    edgeKinds = [];
    edges.forEach(function (e) { if (edgeKinds.indexOf(e.kind) < 0) edgeKinds.push(e.kind); });
    cy = window.cytoscape({
      container: canvas,
      elements: elements,
      style: stylesheet(),
      layout: layoutOptions(),
      minZoom: 0.05,
      maxZoom: 2.5,
      userZoomingEnabled: false,
      boxSelectionEnabled: false,
    });
    cy.on("tap", "node", function (evt) { pick(evt.target); });
    cy.on("tap", function (evt) { if (evt.target === cy) pickCenter(); });
    cy.on("dbltap", "node", function (evt) {
      if (evt.target.data("type") === "decision") revealDecision(evt.target.id());
      else if (!evt.target.data("isCenter")) window.location.href = "/artifacts/" + encodeURIComponent(evt.target.id());
    });
    fitView();
    pickCenter();
  }

  function restyle() {
    if (cy) cy.style(stylesheet());
  }

  new MutationObserver(restyle).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });
  canvas.addEventListener("wheel", onWheel, { passive: false });
  document.getElementById("pd-context-zoom-in").addEventListener("click", function () { zoomBy(1.25); });
  document.getElementById("pd-context-zoom-out").addEventListener("click", function () { zoomBy(0.8); });
  document.getElementById("pd-context-zoom-fit").addEventListener("click", fitView);

  function start() {
    if (started) return;
    started = true;
    say("Loading…");
    Promise.all([
      loadScript(),
      fetch(contextUrl, { credentials: "same-origin", headers: { Accept: "application/json" } }).then(function (r) {
        if (!r.ok) throw new Error("status " + r.status);
        return r.json();
      }),
    ])
      .then(function (results) {
        say("");
        render(results[1]);
      })
      .catch(function () {
        started = false;
        say("Could not load the context map.");
      });
  }

  document.addEventListener("artifact-connections-map-shown", function () {
    if (cy) {
      cy.resize();
      fitView();
    }
  });

  document.addEventListener("artifact-links-changed", function () {
    if (!started) return;
    started = false;
    start();
  });

  if ("IntersectionObserver" in window) {
    new IntersectionObserver(function (entries, obs) {
      if (entries.some(function (e) { return e.isIntersecting; })) {
        obs.disconnect();
        start();
      }
    }).observe(root);
  } else {
    start();
  }
})();
