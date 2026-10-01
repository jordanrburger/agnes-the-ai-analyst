(function () {
  "use strict";

  var root = document.getElementById("pd-context-panel");
  if (!root) return;

  var NODE_TYPES = {
    artifact: { shape: "round-rectangle", color: "--ds-primary" },
    decision: { shape: "diamond", color: "--ds-text-muted", outcomes: { accepted: "--ds-accent-success-line", rejected: "--ds-accent-danger-line", deferred: "--ds-accent-warn-line" } },
  };
  var FALLBACK_TYPE = { shape: "ellipse", color: "--ds-text-muted" };
  var EDGE_KINDS = {
    related: { style: "solid", arrow: "none", label: "Related" },
    reference: { style: "dashed", arrow: "triangle", label: "References" },
    decision: { style: "dotted", arrow: "none", label: "Decision" },
    supersedes: { style: "dotted", arrow: "triangle", label: "Supersedes" },
  };

  var id = root.getAttribute("data-artifact-id");
  var contextUrl = root.getAttribute("data-context-url");
  var scriptUrl = root.getAttribute("data-cytoscape-url");
  var canvas = document.getElementById("pd-context-canvas");
  var emptyEl = document.getElementById("pd-context-empty");
  var statusEl = document.getElementById("pd-context-status");
  var panelEl = document.getElementById("pd-context-side");
  var layoutBtn = document.getElementById("pd-context-layout");
  var legendEl = document.getElementById("pd-context-legend");
  var cy = null;
  var ringsOn = false;
  var started = false;

  function token(name) {
    return getComputedStyle(root).getPropertyValue(name).trim();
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
    var border = token("--ds-border");
    var accent = token("--ds-primary");
    var sheet = [
      {
        selector: "node",
        style: {
          label: "data(label)",
          color: text,
          "font-size": 11,
          "text-wrap": "ellipsis",
          "text-max-width": 110,
          "text-valign": "bottom",
          "text-margin-y": 4,
          "background-color": token(FALLBACK_TYPE.color),
          shape: FALLBACK_TYPE.shape,
          "border-width": 1,
          "border-color": border,
          width: 26,
          height: 26,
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
    sheet.push({ selector: "node[?superseded]", style: { "background-opacity": 0.4, "border-style": "dashed" } });
    sheet.push({ selector: "node[?isDraft]", style: { "background-opacity": 0.45, "border-style": "dashed" } });
    sheet.push({ selector: "node[?isCenter]", style: { width: 38, height: 38, "border-width": 3, "border-color": accent, "font-weight": "bold" } });
    sheet.push({ selector: "edge", style: { width: 1.5, "line-color": muted, "target-arrow-color": muted, "curve-style": "bezier" } });
    Object.keys(EDGE_KINDS).forEach(function (name) {
      var k = EDGE_KINDS[name];
      sheet.push({ selector: 'edge[kind = "' + name + '"]', style: { "line-style": k.style, "target-arrow-shape": k.arrow } });
    });
    sheet.push({ selector: ".faded", style: { opacity: 0.2 } });
    sheet.push({ selector: "node.picked", style: { "border-width": 3, "border-color": accent } });
    sheet.push({ selector: "edge.lit", style: { width: 2.5, "line-color": accent, "target-arrow-color": accent } });
    return sheet;
  }

  function layoutOptions() {
    if (ringsOn) {
      return {
        name: "concentric",
        padding: 20,
        animate: false,
        concentric: function (n) { return n.data("isCenter") ? 2 : 1; },
        levelWidth: function () { return 1; },
      };
    }
    return { name: "cose", padding: 20, animate: false, nodeRepulsion: function () { return 9000; } };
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

  function revealDecision(decisionId) {
    var section = document.getElementById("pd-decisions");
    if (!section) return;
    var toggle = section.querySelector("[data-section-toggle]");
    if (section.classList.contains("is-collapsed") && toggle) toggle.click();
    var row = section.querySelector('[data-decision-id="' + decisionId + '"]') || section;
    row.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function showSide(node) {
    panelEl.textContent = "";
    if (!node) {
      panelEl.hidden = true;
      return;
    }
    var d = node.data();
    panelEl.appendChild(el("strong", "pd-context__side-title", d.title));
    if (d.type === "decision") {
      var outcome = d.outcome ? d.outcome.charAt(0).toUpperCase() + d.outcome.slice(1) : "";
      panelEl.appendChild(el("span", "pd-context__side-meta", d.superseded ? outcome + " · superseded" : outcome));
      var show = el("button", "btn btn-secondary btn-sm", "Show in Decisions");
      show.type = "button";
      show.addEventListener("click", function () { revealDecision(d.id); });
      panelEl.appendChild(show);
    } else {
      panelEl.appendChild(el("span", "pd-context__side-meta", d.status === "final" ? "Final" : d.status === "draft" ? "Draft" : d.status || ""));
      var open = el("a", "btn btn-secondary btn-sm", "Open");
      open.href = "/artifacts/" + encodeURIComponent(d.id);
      panelEl.appendChild(open);
    }
    panelEl.hidden = false;
  }

  function reset() {
    cy.elements().removeClass("faded picked lit");
    showSide(null);
  }

  function pick(node) {
    reset();
    cy.elements().not(node.closedNeighborhood()).addClass("faded");
    node.addClass("picked");
    node.connectedEdges().addClass("lit");
    showSide(node);
  }

  function buildLegend(kinds) {
    legendEl.textContent = "";
    kinds.forEach(function (name) {
      var k = EDGE_KINDS[name];
      var item = el("span", "pd-context__legend-item");
      item.appendChild(el("span", "pd-context__swatch pd-context__swatch--" + (k ? k.style : "solid")));
      item.appendChild(el("span", null, k ? k.label : name));
      legendEl.appendChild(item);
    });
  }

  function clear() {
    if (cy) {
      cy.destroy();
      cy = null;
    }
    showSide(null);
    canvas.hidden = true;
    emptyEl.hidden = true;
    legendEl.hidden = true;
    layoutBtn.hidden = true;
  }

  function render(data) {
    clear();
    var nodes = data.nodes || [];
    var edges = data.edges || [];
    if (nodes.length < 2 || !edges.length) {
      emptyEl.hidden = false;
      return;
    }
    canvas.hidden = false;
    var elements = nodes.map(function (n) {
      return {
        data: { id: n.id, type: n.type, title: n.title, status: n.status, outcome: n.outcome, superseded: !!n.superseded, label: n.title, isCenter: !!n.is_center, isDraft: n.status === "draft" },
      };
    });
    edges.forEach(function (e, i) {
      elements.push({ data: { id: "e" + i, source: e.source, target: e.target, kind: e.kind } });
    });
    cy = window.cytoscape({ container: canvas, elements: elements, style: stylesheet(), layout: layoutOptions(), minZoom: 0.4, maxZoom: 2.5 });
    cy.on("tap", "node", function (evt) { pick(evt.target); });
    cy.on("tap", function (evt) { if (evt.target === cy) reset(); });
    cy.on("dbltap", "node", function (evt) {
      if (evt.target.data("type") === "decision") revealDecision(evt.target.id());
      else window.location.href = "/artifacts/" + encodeURIComponent(evt.target.id());
    });
    var kinds = [];
    edges.forEach(function (e) { if (kinds.indexOf(e.kind) < 0) kinds.push(e.kind); });
    buildLegend(kinds);
    legendEl.hidden = false;
    layoutBtn.hidden = false;
  }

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

  document.addEventListener("artifact-links-changed", function () {
    if (!started) return;
    started = false;
    start();
  });

  layoutBtn.addEventListener("click", function () {
    ringsOn = !ringsOn;
    layoutBtn.textContent = ringsOn ? "Force layout" : "Rings";
    layoutBtn.setAttribute("aria-pressed", ringsOn ? "true" : "false");
    if (cy) cy.layout(layoutOptions()).run();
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
