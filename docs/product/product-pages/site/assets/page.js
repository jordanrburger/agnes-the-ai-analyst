(function () {
  var PAGE = window.__PAGE__ || { titles: {} };
  var LANGS = ["en", "cs"];
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  var current = null;
  var mermaidReady = false;
  var DG_FONT = 16;
  var DG_MIN_PX = 12.5;

  function parseHash() {
    var raw = "";
    try { raw = decodeURIComponent((location.hash || "").slice(1)); } catch (e) { raw = (location.hash || "").slice(1); }
    var out = { lang: null, anchor: null };
    raw.split("&").forEach(function (part) {
      if (!part) return;
      if (part.indexOf("lang=") === 0) {
        var l = part.slice(5).toLowerCase();
        if (l === "cz") l = "cs";
        if (LANGS.indexOf(l) >= 0) out.lang = l;
      } else if (part.indexOf("=") < 0) {
        out.anchor = part;
      }
    });
    return out;
  }

  function defaultLang() {
    var nav = (navigator.languages && navigator.languages[0]) || navigator.language || "en";
    return /^cs\b|^cs-|^cz/i.test(nav) ? "cs" : "en";
  }

  function pane(lang) { return document.querySelector('.pane[data-pane="' + (lang || current) + '"]'); }

  function setHash(anchor) {
    var parts = [];
    if (anchor) parts.push(anchor);
    parts.push("lang=" + current);
    try { history.replaceState(null, "", "#" + parts.join("&")); } catch (e) {}
  }

  function updateCrossLinks() {
    var links = document.querySelectorAll("a[data-xbase]");
    for (var i = 0; i < links.length; i++) {
      var a = links[i];
      var parts = [];
      var anchor = a.getAttribute("data-xanchor");
      if (anchor) parts.push(anchor);
      parts.push("lang=" + current);
      a.setAttribute("href", a.getAttribute("data-xbase") + "#" + parts.join("&"));
    }
  }

  function anchorEl(anchor, lang) {
    var p = pane(lang);
    if (!p || !anchor) return null;
    if (anchor === "top") return p.querySelector('[data-anchor="top"]');
    var sel = '[data-anchor="' + (window.CSS && CSS.escape ? CSS.escape(anchor) : anchor) + '"]';
    return p.querySelector(sel);
  }

  function scrollToAnchor(anchor, smooth) {
    var el = anchorEl(anchor);
    if (!el) return false;
    var bar = document.querySelector(".topbar");
    var offset = (bar ? bar.offsetHeight : 56) + 16;
    var y = anchor === "top" ? 0 : el.getBoundingClientRect().top + window.pageYOffset - offset;
    window.scrollTo({ top: Math.max(0, y), behavior: smooth && !reduced ? "smooth" : "auto" });
    try { el.focus({ preventScroll: true }); } catch (e) {}
    return true;
  }

  function visibleSection() {
    var p = pane();
    if (!p) return null;
    var heads = p.querySelectorAll("h2[data-anchor], h3[data-anchor]");
    var best = null;
    for (var i = 0; i < heads.length; i++) {
      if (heads[i].getBoundingClientRect().top < 140) best = heads[i].getAttribute("data-anchor");
      else break;
    }
    return best;
  }

  function mermaidConfig() {
    var light = {
      background: "#ffffff", primaryColor: "#e0f2fe", primaryBorderColor: "#0369a1", primaryTextColor: "#0f172a",
      secondaryColor: "#ecfdf5", secondaryBorderColor: "#047857", secondaryTextColor: "#0f172a",
      tertiaryColor: "#f5f7fb", tertiaryBorderColor: "#e2e8f0", tertiaryTextColor: "#0f172a",
      lineColor: "#64748b", textColor: "#0f172a", mainBkg: "#e0f2fe", nodeBorder: "#0369a1", clusterBkg: "#f5f7fb",
      edgeLabelBackground: "#ffffff", actorBkg: "#e0f2fe", actorBorder: "#0369a1", actorTextColor: "#0f172a",
      actorLineColor: "#94a3b8", signalColor: "#475569", signalTextColor: "#0f172a", labelBoxBkgColor: "#f5f7fb",
      labelBoxBorderColor: "#e2e8f0", labelTextColor: "#0f172a", noteBkgColor: "#fef3c7", noteBorderColor: "#d97706",
      sequenceNumberColor: "#ffffff", activationBkgColor: "#bae6fd", activationBorderColor: "#0369a1"
    };
    var night = {
      background: "#111a2b", primaryColor: "#0c2a40", primaryBorderColor: "#38bdf8", primaryTextColor: "#e6edf6",
      secondaryColor: "#0b2e25", secondaryBorderColor: "#34d399", secondaryTextColor: "#e6edf6",
      tertiaryColor: "#0f1828", tertiaryBorderColor: "#22304a", tertiaryTextColor: "#e6edf6",
      lineColor: "#8d9bb1", textColor: "#e6edf6", mainBkg: "#0c2a40", nodeBorder: "#38bdf8", clusterBkg: "#0f1828",
      edgeLabelBackground: "#111a2b", actorBkg: "#0c2a40", actorBorder: "#38bdf8", actorTextColor: "#e6edf6",
      actorLineColor: "#475569", signalColor: "#a9b6c9", signalTextColor: "#e6edf6", labelBoxBkgColor: "#0f1828",
      labelBoxBorderColor: "#22304a", labelTextColor: "#e6edf6", noteBkgColor: "#3a2a07", noteBorderColor: "#fbbf24",
      sequenceNumberColor: "#0b1220", activationBkgColor: "#0c2a40", activationBorderColor: "#38bdf8"
    };
    var vars = dark ? night : light;
    vars.fontFamily = "Inter, ui-sans-serif, system-ui, sans-serif";
    vars.fontSize = DG_FONT + "px";
    return {
      startOnLoad: false,
      theme: "base",
      securityLevel: "strict",
      themeVariables: vars,
      flowchart: { htmlLabels: true, curve: "basis", useMaxWidth: false, padding: 14, nodeSpacing: 44, rankSpacing: 52 },
      sequence: { useMaxWidth: false, mirrorActors: false, wrap: true, messageAlign: "center", actorFontSize: DG_FONT, messageFontSize: DG_FONT, noteFontSize: DG_FONT - 1 }
    };
  }

  function showFallback(pre) {
    var fig = pre.closest(".diagram");
    if (!fig) return;
    var canvas = fig.querySelector(".dg-canvas");
    var fb = fig.querySelector(".dg-fallback-wrap");
    if (canvas) canvas.hidden = true;
    if (fb) fb.hidden = false;
  }

  function svgNaturalWidth(svg) {
    var vb = svg.viewBox && svg.viewBox.baseVal;
    if (vb && vb.width) return vb.width;
    var w = parseFloat(svg.getAttribute("width"));
    return w > 0 ? w : 0;
  }

  function sizeDiagram(pre) {
    var svg = pre.querySelector("svg");
    if (!svg) return;
    var canvas = pre.closest(".dg-canvas");
    var natural = svgNaturalWidth(svg);
    if (!canvas || !natural) return;
    var cs = getComputedStyle(canvas);
    var avail = canvas.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    var minWidth = natural * (DG_MIN_PX / DG_FONT);
    var width = Math.max(Math.min(natural, avail), minWidth);
    svg.removeAttribute("height");
    svg.style.maxWidth = "none";
    svg.style.width = Math.round(width) + "px";
    svg.style.height = "auto";
    var scrolls = width > avail + 1;
    var btn = canvas.closest(".diagram").querySelector(".dg-open");
    if (btn) btn.hidden = width >= natural - 1;
    canvas.classList.toggle("is-scroll", scrolls);
    if (scrolls) {
      canvas.setAttribute("tabindex", "0");
      canvas.setAttribute("role", "region");
      var title = canvas.closest(".diagram").querySelector(".fig-title");
      if (title) canvas.setAttribute("aria-label", title.textContent);
    } else {
      canvas.removeAttribute("tabindex");
      canvas.removeAttribute("role");
      canvas.removeAttribute("aria-label");
    }
  }

  function afterRender(pre) {
    if (!pre.querySelector("svg")) { showFallback(pre); return; }
    sizeDiagram(pre);
  }

  function resizeDiagrams() {
    var p = pane();
    if (!p) return;
    var pres = p.querySelectorAll(".dg-canvas pre.mermaid");
    for (var i = 0; i < pres.length; i++) {
      if (pres[i].closest(".dg-overlay")) continue;
      sizeDiagram(pres[i]);
    }
  }

  var overlay = null;

  function closeOverlay() {
    if (!overlay) return;
    var o = overlay;
    overlay = null;
    if (o.svg && o.home) {
      o.svg.style.width = o.prevWidth;
      o.home.appendChild(o.svg);
    }
    if (o.el.parentNode) o.el.parentNode.removeChild(o.el);
    document.documentElement.classList.remove("dg-locked");
    if (o.home) sizeDiagram(o.home);
    try { o.trigger.focus({ preventScroll: true }); } catch (e) {}
  }

  function openOverlay(btn) {
    var fig = btn.closest(".diagram");
    var pre = fig && fig.querySelector(".dg-canvas pre.mermaid");
    var svg = pre && pre.querySelector("svg");
    if (!svg) return;
    closeOverlay();
    var titleEl = fig.querySelector(".fig-title");
    var el = document.createElement("div");
    el.className = "dg-overlay";
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-modal", "true");
    var bar = document.createElement("div");
    bar.className = "dg-ov-bar";
    var h = document.createElement("p");
    h.className = "dg-ov-title";
    h.textContent = titleEl ? titleEl.textContent : "";
    var close = document.createElement("button");
    close.type = "button";
    close.className = "dg-ov-close";
    close.textContent = btn.getAttribute("data-close") || "Close";
    bar.appendChild(h);
    bar.appendChild(close);
    var body = document.createElement("div");
    body.className = "dg-ov-body";
    body.setAttribute("tabindex", "0");
    var stage = document.createElement("div");
    stage.className = "dg-ov-stage";
    body.appendChild(stage);
    el.appendChild(bar);
    el.appendChild(body);
    if (titleEl) el.setAttribute("aria-label", titleEl.textContent);
    var prevWidth = svg.style.width;
    svg.style.width = Math.round(svgNaturalWidth(svg)) + "px";
    stage.appendChild(svg);
    document.body.appendChild(el);
    document.documentElement.classList.add("dg-locked");
    overlay = { el: el, svg: svg, home: pre, prevWidth: prevWidth, trigger: btn };
    close.focus();
  }

  function renderDiagrams(lang) {
    var p = pane(lang);
    if (!p) return;
    var nodes = Array.prototype.slice.call(p.querySelectorAll('pre.mermaid[data-pending="1"]'));
    if (!nodes.length) return;
    nodes.forEach(function (n) { n.removeAttribute("data-pending"); });
    if (!window.mermaid) { nodes.forEach(showFallback); return; }
    if (!mermaidReady) {
      try { window.mermaid.initialize(mermaidConfig()); mermaidReady = true; } catch (e) { nodes.forEach(showFallback); return; }
    }
    var check = function () { nodes.forEach(afterRender); };
    try {
      if (typeof window.mermaid.run === "function") {
        var res = window.mermaid.run({ nodes: nodes, suppressErrors: true });
        if (res && typeof res.then === "function") res.then(check, check); else check();
      } else if (typeof window.mermaid.init === "function") {
        window.mermaid.init(undefined, nodes);
        check();
      } else {
        nodes.forEach(showFallback);
      }
    } catch (e) {
      check();
    }
  }

  function syncToc() {
    var p = pane();
    if (!p) return;
    var d = p.querySelector(".toc-d");
    if (!d) return;
    var wide = window.matchMedia("(min-width: 1081px)").matches;
    if (wide) d.setAttribute("open", "");
    else if (!d.hasAttribute("data-user")) d.removeAttribute("open");
  }

  function setLang(lang, opts) {
    opts = opts || {};
    if (LANGS.indexOf(lang) < 0) lang = "en";
    var keep = current && current !== lang && window.pageYOffset > 240 ? visibleSection() : null;
    current = lang;
    document.documentElement.setAttribute("lang", lang);
    LANGS.forEach(function (l) {
      var p = pane(l);
      if (p) p.hidden = l !== lang;
    });
    var tagged = document.querySelectorAll("[data-l]");
    for (var i = 0; i < tagged.length; i++) tagged[i].hidden = tagged[i].getAttribute("data-l") !== lang;
    var btns = document.querySelectorAll("[data-set-lang]");
    for (var j = 0; j < btns.length; j++) btns[j].setAttribute("aria-pressed", String(btns[j].getAttribute("data-set-lang") === lang));
    if (PAGE.titles && PAGE.titles[lang]) document.title = PAGE.titles[lang];
    updateCrossLinks();
    syncToc();
    renderDiagrams(lang);
    if (keep && !opts.noScroll) scrollToAnchor(keep, false);
    if (opts.updateHash) setHash(keep || parseHash().anchor);
    updateActive();
  }

  function updateActive() {
    var p = pane();
    if (!p) return;
    var heads = p.querySelectorAll("h2[data-anchor]");
    var active = null;
    for (var i = 0; i < heads.length; i++) {
      if (heads[i].getBoundingClientRect().top < 160) active = heads[i].getAttribute("data-anchor");
    }
    var links = p.querySelectorAll(".toc a[data-toc]");
    for (var k = 0; k < links.length; k++) {
      if (links[k].getAttribute("data-toc") === active) links[k].setAttribute("aria-current", "true");
      else links[k].removeAttribute("aria-current");
    }
  }

  function applyHash(smooth) {
    var h = parseHash();
    if (h.lang && h.lang !== current) setLang(h.lang, { noScroll: true });
    if (h.anchor) {
      requestAnimationFrame(function () { scrollToAnchor(h.anchor, smooth); });
    }
  }

  function copyText(text, done) {
    var fallback = function () {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      document.body.removeChild(ta);
      done(ok);
    };
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () { done(true); }, fallback);
        return;
      }
    } catch (e) {}
    fallback();
  }

  document.addEventListener("click", function (ev) {
    var t = ev.target;
    if (!(t instanceof Element)) return;
    var langBtn = t.closest("[data-set-lang]");
    if (langBtn) {
      setLang(langBtn.getAttribute("data-set-lang"), { updateHash: true });
      return;
    }
    var openBtn = t.closest(".dg-open");
    if (openBtn) { openOverlay(openBtn); return; }
    if (overlay && (t.closest(".dg-ov-close") || t === overlay.el || t.classList.contains("dg-ov-body") || t.classList.contains("dg-ov-stage"))) {
      closeOverlay();
      return;
    }
    var copyBtn = t.closest(".copy");
    if (copyBtn) {
      var code = copyBtn.closest(".code").querySelector("pre code");
      var label = copyBtn.textContent;
      copyText(code ? code.textContent : "", function (ok) {
        if (!ok) return;
        copyBtn.textContent = copyBtn.getAttribute("data-copied") || "Copied";
        copyBtn.classList.add("is-done");
        setTimeout(function () { copyBtn.textContent = label; copyBtn.classList.remove("is-done"); }, 1600);
      });
      return;
    }
    var summary = t.closest(".toc summary");
    if (summary) {
      var d = summary.parentElement;
      if (window.matchMedia("(min-width: 1081px)").matches) { ev.preventDefault(); return; }
      d.setAttribute("data-user", "1");
      return;
    }
    var a = t.closest("a[data-local]");
    if (a) {
      var href = a.getAttribute("href") || "";
      if (href.charAt(0) !== "#") return;
      ev.preventDefault();
      var anchor = href.slice(1).split("&")[0];
      if (anchor === "main") {
        var m = pane().querySelector(".main");
        if (m) { m.setAttribute("tabindex", "-1"); m.focus(); }
        return;
      }
      if (scrollToAnchor(anchor, true)) setHash(anchor === "top" ? null : anchor);
      var tocD = a.closest(".toc-d");
      if (tocD && !window.matchMedia("(min-width: 1081px)").matches) tocD.removeAttribute("open");
    }
  });

  document.addEventListener("keydown", function (ev) {
    if (!overlay) return;
    if (ev.key === "Escape") { ev.preventDefault(); closeOverlay(); return; }
    if (ev.key === "Tab") {
      ev.preventDefault();
      var stops = [overlay.el.querySelector(".dg-ov-close"), overlay.el.querySelector(".dg-ov-body")];
      var next = stops[0] === document.activeElement ? stops[1] : stops[0];
      if (next) next.focus();
    }
  });
  var resizeTimer = null;
  window.addEventListener("resize", function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(resizeDiagrams, 150);
  });
  window.addEventListener("hashchange", function () { applyHash(true); });
  var ticking = false;
  window.addEventListener("scroll", function () {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(function () { ticking = false; updateActive(); });
  }, { passive: true });
  if (window.matchMedia) {
    var mq = window.matchMedia("(min-width: 1081px)");
    if (mq.addEventListener) mq.addEventListener("change", syncToc);
  }

  var initial = parseHash();
  setLang(initial.lang || defaultLang(), { noScroll: true });
  if (initial.anchor) {
    var go = function () { scrollToAnchor(initial.anchor, false); };
    requestAnimationFrame(go);
    window.addEventListener("load", go);
  }
})();
