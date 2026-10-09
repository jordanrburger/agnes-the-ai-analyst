(function () {
  var D = window.__NEWS__;
  var app = document.getElementById("nw-app");
  if (!D || !app) return;

  var KINDS = ["new", "improved", "fixed", "changed", "deprecated", "removed"];
  var PRESETS = ["7d", "14d", "30d", "month", "prev-month", "quarter", "prev-quarter", "all"];
  var STATUS_CLS = { "Available": "avail", "Admin turns on": "admin", "Experimental": "exp" };
  var MON_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var MON_CS = ["ledna", "února", "března", "dubna", "května", "června", "července", "srpna", "září", "října", "listopadu", "prosince"];
  var COLLAPSED_CHIPS = 4;

  var L = {
    en: {
      title: "What's new in Agnes",
      period: "Period",
      presets: { "7d": "Last 7 days", "14d": "Last 14 days", "30d": "Last 30 days", "month": "This month", "prev-month": "Last month", "quarter": "This quarter", "prev-quarter": "Last quarter", "all": "All" },
      custom: "Custom period",
      from: "From",
      to: "To",
      copy: "Copy link to this view",
      copied: "Link copied",
      copyFallback: "Copy this link:",
      chart: "Product updates per week",
      showChart: "Show weekly chart",
      hideChart: "Hide weekly chart",
      hint: "Drag the handles or use the arrow keys to pick days. Page Up and Page Down move by a week.",
      fromHandle: "Start date",
      toHandle: "End date",
      themes: "Themes",
      allThemes: "All themes",
      moreThemes: function (n) { return "Show " + n + " more themes"; },
      fewerThemes: "Show fewer themes",
      kinds: { "new": "New", "improved": "Improved", "fixed": "Fixed", "changed": "Changed", "deprecated": "Deprecated", "removed": "Removed" },
      status: { "Available": "Available", "Admin turns on": "Admin turns on", "Experimental": "Experimental" },
      days: function (n) { return n === 1 ? "1 day" : n + " days"; },
      count: function (u, m, t) { return (u === 1 ? "1 update" : u + " updates") + ", " + (m === 1 ? "1 highlight" : m + " highlights") + ", in " + (t === 1 ? "1 theme" : t + " themes"); },
      countHl: function (m, t) { return (m === 1 ? "1 highlight" : m + " highlights") + " in " + (t === 1 ? "1 theme" : t + " themes"); },
      hlOnly: "Highlights only",
      admOn: "Include admin and technical changes",
      admTag: "For admins",
      admHidden: function (n) { return n === 1 ? "1 admin action hidden" : n + " admin actions hidden"; },
      admShow: "Include admin changes",
      hlCount: function (n) { return n === 1 ? "1 highlight" : n + " highlights"; },
      allUpdates: "Show all updates",
      highlight: "Highlight",
      more: function (n) { return n === 1 ? "1 more update" : n + " more updates"; },
      less: function (n) { return n === 1 ? "Hide 1 update" : "Hide " + n + " updates"; },
      themeCount: function (n) { return n === 1 ? "1 update" : n + " updates"; },
      inAgnes: "In Agnes:",
      requires: "Requires",
      action: "Action needed",
      readMore: function (p) { return "Read more in " + p; },
      noPage: function (p) { return "More in " + p + " (page coming soon)"; },
      emptyH: "No updates match these filters",
      emptyT: "Try a longer period or another theme.",
      outsideH: "This period is outside this edition's coverage",
      outsideT: function (r) { return "This edition covers " + r + "."; },
      clearThemes: "Show all themes",
      showAll: "Show the whole edition",
      before: function (d) { return "This edition starts on " + d + "; earlier changes are not listed."; },
      after: function (d) { return "Changes after " + d + " are not reviewed yet and are not listed."; },
      weekOf: function (a, b, n) { return a + " – " + b + ": " + n; },
      chartLabel: "Product updates per week. "
    },
    cs: {
      title: "Co je nového v Agnes",
      period: "Období",
      presets: { "7d": "Posledních 7 dní", "14d": "Posledních 14 dní", "30d": "Posledních 30 dní", "month": "Tento měsíc", "prev-month": "Minulý měsíc", "quarter": "Toto čtvrtletí", "prev-quarter": "Minulé čtvrtletí", "all": "Vše" },
      custom: "Vlastní období",
      from: "Od",
      to: "Do",
      copy: "Zkopírovat odkaz na tento pohled",
      copied: "Odkaz zkopírován",
      copyFallback: "Zkopírujte si tento odkaz:",
      chart: "Novinky v produktu po týdnech",
      showChart: "Zobrazit graf po týdnech",
      hideChart: "Skrýt graf po týdnech",
      hint: "Táhněte úchyty nebo použijte šipky pro výběr dnů. Page Up a Page Down posouvají o týden.",
      fromHandle: "Datum od",
      toHandle: "Datum do",
      themes: "Témata",
      allThemes: "Všechna témata",
      moreThemes: function (n) { return "Zobrazit dalších " + n + " témat"; },
      fewerThemes: "Zobrazit méně témat",
      kinds: { "new": "Nové", "improved": "Vylepšeno", "fixed": "Opraveno", "changed": "Změněno", "deprecated": "Ukončuje se", "removed": "Odstraněno" },
      status: { "Available": "Dostupné", "Admin turns on": "Zapíná admin", "Experimental": "Experimentální" },
      days: function (n) { return n + " " + csPlural(n, "den", "dny", "dní"); },
      count: function (u, m, t) { return u + " " + csPlural(u, "novinka", "novinky", "novinek") + ", z toho " + m + " " + csPlural(m, "hlavní", "hlavní", "hlavních") + " · " + t + " " + csPlural(t, "téma", "témata", "témat"); },
      countHl: function (m, t) { return m + " " + csPlural(m, "hlavní novinka", "hlavní novinky", "hlavních novinek") + " · " + t + " " + csPlural(t, "téma", "témata", "témat"); },
      hlOnly: "Jen to hlavní",
      admOn: "Zahrnout změny pro administrátory",
      admTag: "Pro administrátory",
      admHidden: function (n) { return n + " " + csPlural(n, "skrytý úkol", "skryté úkoly", "skrytých úkolů") + " pro administrátory"; },
      admShow: "Zahrnout změny pro administrátory",
      hlCount: function (n) { return n + " " + csPlural(n, "hlavní", "hlavní", "hlavních"); },
      allUpdates: "Zobrazit všechny novinky",
      highlight: "Hlavní novinka",
      more: function (n) { return "Další změny (" + n + ")"; },
      less: function (n) { return "Skrýt další změny (" + n + ")"; },
      themeCount: function (n) { return n + " " + csPlural(n, "novinka", "novinky", "novinek"); },
      inAgnes: "V Agnes:",
      requires: "Předpoklady",
      action: "Je potřeba udělat",
      readMore: function (p) { return "Více na stránce " + p; },
      noPage: function (p) { return "Více na stránce " + p + " (připravuje se)"; },
      emptyH: "Těmto filtrům neodpovídá žádná novinka",
      emptyT: "Zkuste delší období nebo jiné téma.",
      outsideH: "Toto období je mimo rozsah tohoto vydání",
      outsideT: function (r) { return "Toto vydání pokrývá " + r + "."; },
      clearThemes: "Zobrazit všechna témata",
      showAll: "Zobrazit celé vydání",
      before: function (d) { return "Toto vydání začíná " + d + "; starší změny v něm nejsou."; },
      after: function (d) { return "Změny po " + d + " ještě nejsou zkontrolované a nejsou tu uvedené."; },
      weekOf: function (a, b, n) { return a + " – " + b + ": " + n; },
      chartLabel: "Novinky v produktu po týdnech. "
    }
  };

  function csPlural(n, one, few, many) {
    if (n === 1) return one;
    if (n >= 2 && n <= 4) return few;
    return many;
  }

  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function dn(s) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || "");
    if (!m) return null;
    var y = +m[1], mo = +m[2], d = +m[3];
    var n = Date.UTC(y, mo - 1, d) / 864e5;
    var back = new Date(n * 864e5);
    if (back.getUTCMonth() !== mo - 1 || back.getUTCDate() !== d) return null;
    return n;
  }
  function parts(n) { var d = new Date(n * 864e5); return { y: d.getUTCFullYear(), m: d.getUTCMonth(), d: d.getUTCDate(), wd: (d.getUTCDay() + 6) % 7 }; }
  function ds(n) { var p = parts(n); return p.y + "-" + pad(p.m + 1) + "-" + pad(p.d); }
  function firstOf(y, m) { return Date.UTC(y, m, 1) / 864e5; }
  function todayN() { var t = new Date(); return Date.UTC(t.getFullYear(), t.getMonth(), t.getDate()) / 864e5; }

  function fmtDate(n, lang, withYear) {
    var p = parts(n);
    if (lang === "cs") return p.d + ". " + MON_CS[p.m] + (withYear === false ? "" : " " + p.y);
    return p.d + " " + MON_EN[p.m] + (withYear === false ? "" : " " + p.y);
  }
  function fmtRange(a, b, lang) {
    if (a === b) return fmtDate(a, lang);
    return fmtDate(a, lang, parts(a).y !== parts(b).y) + " – " + fmtDate(b, lang);
  }
  function fmtAxis(n, lang) {
    var p = parts(n);
    return lang === "cs" ? p.d + ". " + (p.m + 1) + "." : p.d + " " + MON_EN[p.m];
  }

  function h(s) {
    return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; });
  }

  var covStart = dn(D.coverage_start);
  var covEnd = dn(D.reviewed_through_date);
  var domStart = covStart - parts(covStart).wd;
  var domEnd = covEnd + (6 - parts(covEnd).wd);
  var domDays = domEnd - domStart + 1;
  var weeksN = domDays / 7;
  var PILLAR = {};
  var PILLAR_ORDER = {};
  D.pillars.forEach(function (p, i) { PILLAR[p.id] = p; PILLAR_ORDER[p.id] = i; });
  D.entries.forEach(function (e) { e.n = dn(e.date); });
  var usedPillars = D.pillars.filter(function (p) { return D.entries.some(function (e) { return e.pillar === p.id; }); });

  var state = { lang: "en", preset: "14d", from: null, to: null, themes: [], hl: false, adm: false };
  var expanded = {};
  var dragging = false;
  var chartOpen = false;
  var chipsOpen = false;
  var els = {};

  function defaultLang() {
    var nav = (navigator.languages && navigator.languages[0]) || navigator.language || "en";
    return /^cs\b|^cs-|^cz/i.test(nav) ? "cs" : "en";
  }

  function readHash() {
    var raw = (location.hash || "").replace(/^#/, "");
    var q = {};
    raw.split("&").forEach(function (part) {
      var i = part.indexOf("=");
      if (i < 0) return;
      var k = part.slice(0, i), v = part.slice(i + 1);
      try { v = decodeURIComponent(v); } catch (e) {}
      q[k] = v;
    });
    var lang = (q.lang || "").toLowerCase();
    if (lang === "cz") lang = "cs";
    state.lang = lang === "en" || lang === "cs" ? lang : defaultLang();
    var f = dn(q.from), t = dn(q.to);
    if (f !== null && t !== null) {
      state.preset = null;
      state.from = Math.min(f, t);
      state.to = Math.max(f, t);
    } else {
      state.preset = PRESETS.indexOf(q.range) >= 0 ? q.range : "14d";
      state.from = state.to = null;
    }
    state.themes = (q.theme || "").split(",").filter(function (id) { return PILLAR[id]; });
    state.hl = q.hl === "1";
    state.adm = q.adm === "1";
  }

  function hashString() {
    var p = [];
    if (state.preset) p.push("range=" + state.preset);
    else p.push("from=" + ds(state.from), "to=" + ds(state.to));
    p.push("lang=" + state.lang);
    if (state.themes.length) p.push("theme=" + state.themes.join(","));
    if (state.hl) p.push("hl=1");
    if (state.adm) p.push("adm=1");
    return "#" + p.join("&");
  }

  function writeHash() {
    try { history.replaceState(null, "", hashString()); } catch (e) {}
  }

  function resolve() {
    if (!state.preset) return [state.from, state.to];
    var t = todayN();
    var p = parts(t);
    var q = Math.floor(p.m / 3) * 3;
    switch (state.preset) {
      case "7d": return [t - 6, t];
      case "30d": return [t - 29, t];
      case "month": return [firstOf(p.y, p.m), t];
      case "prev-month": return [firstOf(p.y, p.m - 1), firstOf(p.y, p.m) - 1];
      case "quarter": return [firstOf(p.y, q), t];
      case "prev-quarter": return [firstOf(p.y, q - 3), firstOf(p.y, q) - 1];
      case "all": return [covStart, covEnd];
      default: return [t - 13, t];
    }
  }

  function isTop(e) { return e.major || !!e.action_en; }
  function themeOk(e) { return !state.themes.length || state.themes.indexOf(e.pillar) >= 0; }
  function hlOk(e) { return !state.hl || isTop(e); }
  function admOk(e) { return state.adm || !e.admin; }
  function shown(e) { return admOk(e) && hlOk(e); }

  function t() { return L[state.lang]; }

  function buildPanel() {
    var tx = t();
    var presetBtns = PRESETS.map(function (k) {
      return '<button type="button" class="preset" data-preset="' + k + '" aria-pressed="false">' + h(tx.presets[k]) + "</button>";
    }).join("");
    var presetOpts = PRESETS.map(function (k) { return '<option value="' + k + '">' + h(tx.presets[k]) + "</option>"; }).join("") +
      '<option value="custom" disabled>' + h(tx.custom) + "</option>";
    var legend = KINDS.map(function (k) { return '<li><span class="sw sw--' + k + '" aria-hidden="true"></span>' + h(tx.kinds[k]) + "</li>"; }).join("");
    var chips = '<button type="button" class="chip" data-theme="" aria-pressed="false">' + h(tx.allThemes) + "</button>" +
      usedPillars.map(function (p, i) {
        return '<button type="button" class="chip' + (i >= COLLAPSED_CHIPS ? " is-extra" : "") + '" data-theme="' + p.id + '" aria-pressed="false">' +
          h(p[state.lang]) + '<span class="chip-n"></span></button>';
      }).join("");
    var extra = Math.max(0, usedPillars.length - COLLAPSED_CHIPS);
    app.innerHTML =
      '<section class="panel" aria-labelledby="nw-period-h">' +
        '<h2 class="sr-only" id="nw-period-h">' + h(tx.period) + "</h2>" +
        '<div class="panel-row">' +
          '<div class="interval"><span class="ctl-label">' + h(tx.period) + '</span><p class="interval-text" id="nw-interval"></p><p class="interval-days" id="nw-days"></p></div>' +
          '<div class="dates"><label><span class="ctl-label">' + h(tx.from) + '</span><input type="date" id="nw-from"></label>' +
          '<label><span class="ctl-label">' + h(tx.to) + '</span><input type="date" id="nw-to"></label></div>' +
          '<button type="button" class="copy-link" id="nw-copy">' + h(tx.copy) + "</button>" +
          '<div class="copy-fallback" id="nw-copy-fb" hidden><label for="nw-copy-input">' + h(tx.copyFallback) + '</label><input id="nw-copy-input" readonly></div>' +
        "</div>" +
        '<div class="panel-row">' +
          '<div class="presets" role="group" aria-label="' + h(tx.period) + '">' + presetBtns + "</div>" +
          '<label class="preset-select-wrap"><span class="ctl-label">' + h(tx.period) + '</span><select id="nw-preset">' + presetOpts + "</select></label>" +
        "</div>" +
        '<button type="button" class="btn hist-toggle" id="nw-hist-toggle" aria-expanded="false" aria-controls="nw-hist"></button>' +
        '<div class="hist" id="nw-hist">' +
          '<div class="hist-head"><p class="hist-title" id="nw-hist-title">' + h(tx.chart) + '</p><ul class="legend">' + legend + "</ul></div>" +
          '<div class="hist-plot" id="nw-plot" role="img"></div>' +
          '<div class="axis" id="nw-axis" aria-hidden="true"></div>' +
          '<div class="slider" id="nw-slider"><div class="slider-track"></div><div class="slider-fill" id="nw-fill"></div>' +
            '<button type="button" class="handle" id="nw-h-from" role="slider" aria-label="' + h(tx.fromHandle) + '" aria-valuemin="0" aria-valuemax="' + (domDays - 1) + '"><span class="handle-tip" aria-hidden="true"></span></button>' +
            '<button type="button" class="handle" id="nw-h-to" role="slider" aria-label="' + h(tx.toHandle) + '" aria-valuemin="0" aria-valuemax="' + (domDays - 1) + '"><span class="handle-tip" aria-hidden="true"></span></button>' +
          "</div>" +
          '<p class="slider-hint">' + h(tx.hint) + "</p>" +
        "</div>" +
        '<div class="themes"><div class="themes-head"><span class="ctl-label" id="nw-themes-l">' + h(tx.themes) + "</span>" +
          '<div class="switches"><button type="button" class="hl-switch" id="nw-hl" role="switch" aria-checked="false"><span class="hl-knob" aria-hidden="true"></span>' + h(tx.hlOnly) + "</button>" +
          '<button type="button" class="hl-switch" id="nw-adm" role="switch" aria-checked="false"><span class="hl-knob" aria-hidden="true"></span>' + h(tx.admOn) + "</button></div></div>" +
          '<div class="chips' + (chipsOpen ? "" : " is-collapsed") + '" id="nw-chips" role="group" aria-labelledby="nw-themes-l">' + chips + "</div>" +
          (extra ? '<button type="button" class="btn chips-more" id="nw-chips-more" aria-expanded="' + chipsOpen + '"></button>' : "") +
        "</div>" +
      "</section>" +
      '<div class="status"><p class="count" id="nw-count" aria-live="polite" aria-atomic="true"></p></div>' +
      '<div id="nw-notices"></div>' +
      '<div id="results" tabindex="-1"></div>';
    els = {
      interval: document.getElementById("nw-interval"),
      days: document.getElementById("nw-days"),
      from: document.getElementById("nw-from"),
      to: document.getElementById("nw-to"),
      copy: document.getElementById("nw-copy"),
      copyFb: document.getElementById("nw-copy-fb"),
      copyInput: document.getElementById("nw-copy-input"),
      select: document.getElementById("nw-preset"),
      histToggle: document.getElementById("nw-hist-toggle"),
      hist: document.getElementById("nw-hist"),
      plot: document.getElementById("nw-plot"),
      axis: document.getElementById("nw-axis"),
      slider: document.getElementById("nw-slider"),
      fill: document.getElementById("nw-fill"),
      hFrom: document.getElementById("nw-h-from"),
      hTo: document.getElementById("nw-h-to"),
      chips: document.getElementById("nw-chips"),
      chipsMore: document.getElementById("nw-chips-more"),
      hl: document.getElementById("nw-hl"),
      adm: document.getElementById("nw-adm"),
      count: document.getElementById("nw-count"),
      notices: document.getElementById("nw-notices"),
      results: document.getElementById("results")
    };
    var axis = "";
    for (var w = 0; w < weeksN; w++) axis += "<span>" + h(fmtAxis(domStart + w * 7, state.lang)) + "</span>";
    els.axis.innerHTML = axis;
    wirePanel();
    setChartOpen(chartOpen);
    setChipsOpen(chipsOpen);
  }

  function setChartOpen(open) {
    chartOpen = open;
    els.hist.classList.toggle("is-open", open);
    els.histToggle.setAttribute("aria-expanded", String(open));
    els.histToggle.textContent = open ? t().hideChart : t().showChart;
  }

  function setChipsOpen(open) {
    chipsOpen = open;
    els.chips.classList.toggle("is-collapsed", !open);
    if (!els.chipsMore) return;
    els.chipsMore.setAttribute("aria-expanded", String(open));
    els.chipsMore.textContent = open ? t().fewerThemes : t().moreThemes(usedPillars.length - COLLAPSED_CHIPS);
  }

  function setRange(from, to, commit) {
    state.preset = null;
    state.from = Math.min(from, to);
    state.to = Math.max(from, to);
    update(commit !== false);
  }

  function setPreset(k) {
    state.preset = k;
    state.from = state.to = null;
    update(true);
  }

  function pct(day) { return ((day - domStart) / domDays) * 100; }
  function clampDom(n) { return Math.max(domStart, Math.min(domEnd, n)); }

  function wirePanel() {
    app.querySelectorAll(".preset").forEach(function (b) {
      b.addEventListener("click", function () { setPreset(b.getAttribute("data-preset")); });
    });
    els.select.addEventListener("change", function () { if (PRESETS.indexOf(els.select.value) >= 0) setPreset(els.select.value); });
    function onDate() {
      var f = dn(els.from.value), to = dn(els.to.value);
      if (f === null || to === null) return;
      setRange(f, to);
    }
    els.from.addEventListener("change", onDate);
    els.to.addEventListener("change", onDate);
    els.copy.addEventListener("click", copyLink);
    els.hl.addEventListener("click", function () { state.hl = !state.hl; update(true); });
    els.adm.addEventListener("click", function () { state.adm = !state.adm; update(true); });
    els.histToggle.addEventListener("click", function () { setChartOpen(!chartOpen); });
    if (els.chipsMore) els.chipsMore.addEventListener("click", function () { setChipsOpen(!chipsOpen); });
    els.chips.addEventListener("click", function (ev) {
      var b = ev.target.closest(".chip");
      if (!b) return;
      var id = b.getAttribute("data-theme");
      if (!id) state.themes = [];
      else {
        var i = state.themes.indexOf(id);
        if (i >= 0) state.themes.splice(i, 1); else state.themes.push(id);
        if (state.themes.length === usedPillars.length) state.themes = [];
      }
      update(true);
    });
    els.plot.addEventListener("click", function (ev) {
      var w = ev.target.closest(".week");
      if (!w) return;
      var s = domStart + (+w.getAttribute("data-w")) * 7;
      setRange(s, s + 6);
    });
    wireSlider();
  }

  function wireSlider() {
    var active = null;
    function dayAt(clientX, which) {
      var r = els.slider.getBoundingClientRect();
      var frac = Math.max(0, Math.min(1, (clientX - r.left) / r.width));
      return which === "from" ? clampDom(domStart + Math.floor(frac * domDays)) : clampDom(domStart + Math.ceil(frac * domDays) - 1);
    }
    function move(clientX) {
      var range = resolve();
      var f = range[0], to = range[1];
      if (active === "from") f = Math.min(dayAt(clientX, "from"), to);
      else to = Math.max(dayAt(clientX, "to"), f);
      state.preset = null;
      state.from = f;
      state.to = to;
      update(false);
    }
    els.slider.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0) return;
      var range = resolve();
      if (ev.target.closest("#nw-h-from")) active = "from";
      else if (ev.target.closest("#nw-h-to")) active = "to";
      else {
        var r = els.slider.getBoundingClientRect();
        var x = ev.clientX - r.left;
        var fx = (pct(clampDom(range[0])) / 100) * r.width;
        var tx = (pct(clampDom(range[1]) + 1) / 100) * r.width;
        active = Math.abs(x - fx) <= Math.abs(x - tx) ? "from" : "to";
      }
      dragging = true;
      try { els.slider.setPointerCapture(ev.pointerId); } catch (e) {}
      (active === "from" ? els.hFrom : els.hTo).focus({ preventScroll: true });
      move(ev.clientX);
      ev.preventDefault();
    });
    els.slider.addEventListener("pointermove", function (ev) { if (dragging) move(ev.clientX); });
    function end() {
      if (!dragging) return;
      dragging = false;
      active = null;
      writeHash();
    }
    els.slider.addEventListener("pointerup", end);
    els.slider.addEventListener("pointercancel", end);
    els.slider.addEventListener("lostpointercapture", end);
    [["from", els.hFrom], ["to", els.hTo]].forEach(function (pair) {
      pair[1].addEventListener("keydown", function (ev) {
        var step = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageDown: -7, PageUp: 7 }[ev.key];
        var range = resolve();
        var f = clampDom(range[0]), to = clampDom(range[1]);
        if (step === undefined && ev.key !== "Home" && ev.key !== "End") return;
        ev.preventDefault();
        if (pair[0] === "from") {
          f = ev.key === "Home" ? domStart : ev.key === "End" ? to : clampDom(f + step);
          f = Math.min(f, to);
        } else {
          to = ev.key === "Home" ? f : ev.key === "End" ? domEnd : clampDom(to + step);
          to = Math.max(to, f);
        }
        setRange(f, to);
      });
    });
  }

  function copyLink() {
    writeHash();
    var url = location.href;
    function done() {
      els.copy.textContent = t().copied;
      els.copy.classList.add("is-done");
      setTimeout(function () { els.copy.textContent = t().copy; els.copy.classList.remove("is-done"); }, 1800);
    }
    function fallback() {
      els.copyFb.hidden = false;
      els.copyInput.value = url;
      els.copyInput.focus();
      els.copyInput.select();
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(done, fallback);
    } else {
      fallback();
    }
  }

  function weekly() {
    var weeks = [];
    for (var w = 0; w < weeksN; w++) weeks.push({ total: 0, k: {} });
    D.entries.forEach(function (e) {
      if (!themeOk(e) || !shown(e)) return;
      var w = Math.floor((e.n - domStart) / 7);
      if (w < 0 || w >= weeksN) return;
      weeks[w].total++;
      weeks[w].k[e.kind] = (weeks[w].k[e.kind] || 0) + 1;
    });
    return weeks;
  }

  function renderChart(from, to) {
    var tx = t();
    var weeks = weekly();
    var max = Math.max.apply(null, weeks.map(function (w) { return w.total; }).concat([1]));
    var label = [];
    els.plot.innerHTML = '<div class="sel-band" id="nw-band"></div>' + weeks.map(function (w, i) {
      var s = domStart + i * 7, e = s + 6;
      var out = e < from || s > to;
      label.push(tx.weekOf(fmtAxis(s, state.lang), fmtAxis(e, state.lang), w.total));
      var segs = KINDS.filter(function (k) { return w.k[k]; }).map(function (k) {
        return '<i class="sw--' + k + '" style="flex:' + w.k[k] + ' 0 0"></i>';
      }).join("");
      var hgt = w.total ? "calc((100% - 20px) * " + (w.total / max).toFixed(4) + ")" : "0";
      return '<div class="week' + (out ? " is-out" : "") + '" data-w="' + i + '"><span class="week-n">' + w.total + '</span><div class="week-bar" style="height:' + hgt + '">' + segs + "</div></div>";
    }).join("");
    els.plot.setAttribute("aria-label", tx.chartLabel + label.join("; "));
    var cf = clampDom(from), ct = clampDom(to);
    var inDomain = !(to < domStart || from > domEnd);
    var band = document.getElementById("nw-band");
    band.hidden = !inDomain;
    band.style.left = pct(cf) + "%";
    band.style.width = (pct(ct + 1) - pct(cf)) + "%";
    els.fill.style.left = pct(cf) + "%";
    els.fill.style.width = inDomain ? (pct(ct + 1) - pct(cf)) + "%" : "0";
    els.hFrom.style.left = pct(cf) + "%";
    els.hTo.style.left = pct(ct + 1) + "%";
    els.hFrom.setAttribute("aria-valuenow", String(cf - domStart));
    els.hTo.setAttribute("aria-valuenow", String(ct - domStart));
    els.hFrom.setAttribute("aria-valuetext", fmtDate(cf, state.lang));
    els.hTo.setAttribute("aria-valuetext", fmtDate(ct, state.lang));
    els.hFrom.querySelector(".handle-tip").textContent = fmtAxis(cf, state.lang);
    els.hTo.querySelector(".handle-tip").textContent = fmtAxis(ct, state.lang);
  }

  function renderChips(from, to) {
    var inRange = {};
    var total = 0;
    D.entries.forEach(function (e) {
      if (e.n < from || e.n > to || !shown(e)) return;
      inRange[e.pillar] = (inRange[e.pillar] || 0) + 1;
      total++;
    });
    els.chips.querySelectorAll(".chip").forEach(function (c) {
      var id = c.getAttribute("data-theme");
      var on = id ? state.themes.indexOf(id) >= 0 : !state.themes.length;
      c.setAttribute("aria-pressed", String(on));
      if (!id) return;
      var n = inRange[id] || 0;
      c.querySelector(".chip-n").textContent = String(n);
      c.classList.toggle("is-zero", n === 0);
    });
  }

  function moreLink(e) {
    var tx = t();
    var lang = state.lang;
    var page = e.link["name_" + lang];
    if (!e.link.url) return '<span class="plain">' + h(tx.noPage(page)) + "</span>";
    var frag = (e.link.anchor ? e.link.anchor + "&" : "") + "lang=" + lang;
    return '<a href="' + h(e.link.url + "#" + frag) + '">' + h(tx.readMore(page)) + "</a>";
  }

  function badge(e) {
    return '<span class="badge badge--' + (STATUS_CLS[e.status] || "neutral") + '"><i aria-hidden="true"></i>' + h(t().status[e.status]) + "</span>";
  }

  function kindLabel(e) {
    return '<span class="kind"><span class="sw sw--' + e.kind + '" aria-hidden="true"></span>' + h(t().kinds[e.kind]) + "</span>";
  }

  function extras(e, lang) {
    var tx = t();
    var req = e["requires_" + lang] ? '<p class="upd-req"><span>' + h(tx.requires) + "</span>" + h(e["requires_" + lang]) + "</p>" : "";
    var act = e["action_" + lang] ? '<p class="action" role="note"><strong>' + h(tx.action) + "</strong>" + h(e["action_" + lang]) + "</p>" : "";
    return req + act;
  }

  function admTag(e) {
    return e.admin ? '<span class="adm-tag">' + h(t().admTag) + "</span>" : "";
  }

  function entryCard(e) {
    var tx = t();
    var lang = state.lang;
    var star = e.major ? '<span class="hl-mark">' + h(tx.highlight) + "</span>" : "";
    return '<li class="upd' + (e.major ? " upd--major" : "") + '" style="--k:var(--k-' + e.kind + ')"><div class="upd-meta"><time datetime="' + e.date + '">' + h(fmtDate(e.n, lang)) + "</time>" +
      kindLabel(e) + star + admTag(e) + badge(e) + "</div>" +
      '<h3 class="upd-title">' + h(e["title_" + lang]) + '</h3><p class="upd-text">' + h(e["summary_" + lang]) + "</p>" + extras(e, lang) +
      '<p class="upd-more">' + moreLink(e) + "</p></li>";
  }

  function entryRow(e) {
    var lang = state.lang;
    return '<li class="row" style="--k:var(--k-' + e.kind + ')"><div class="row-meta"><time datetime="' + e.date + '">' + h(fmtDate(e.n, lang, false)) + "</time>" + kindLabel(e) + admTag(e) + "</div>" +
      '<div class="row-main"><h3 class="row-title">' + h(e["title_" + lang]) + '</h3><p class="row-text">' + h(e["summary_" + lang]) + " " + moreLink(e) + "</p>" + extras(e, lang) + "</div>" +
      '<div class="row-badge">' + badge(e) + "</div></li>";
  }

  function themeSection(id, items) {
    var tx = t();
    var lang = state.lang;
    var p = PILLAR[id];
    var top = items.filter(isTop);
    var rest = items.filter(function (e) { return !isTop(e); });
    var ui = p.ui ? '<span class="theme-ui">' + h(tx.inAgnes) + " " + h(p.ui) + "</span>" : "";
    var body = top.length ? '<ul class="updates">' + top.map(entryCard).join("") + "</ul>" : "";
    if (rest.length && !top.length && rest.length <= 3) {
      body += '<ul class="rows rows--open">' + rest.map(entryRow).join("") + "</ul>";
    } else if (rest.length) {
      var open = !!expanded[id];
      body += '<div class="rest"><button type="button" class="rest-toggle" data-rest="' + id + '" aria-expanded="' + open + '" aria-controls="rest-' + id + '">' +
        '<span class="rest-chev" aria-hidden="true"></span><span class="rest-l">' + h(open ? tx.less(rest.length) : tx.more(rest.length)) + "</span></button>" +
        '<ul class="rows" id="rest-' + id + '"' + (open ? "" : " hidden") + ">" + rest.map(entryRow).join("") + "</ul></div>";
    }
    var hl = top.length;
    return '<section class="theme-sec" aria-labelledby="th-' + id + '"><div class="theme-head"><h2 id="th-' + id + '">' + h(p[lang]) + "</h2>" + ui +
      '<span class="theme-n">' + h(tx.themeCount(items.length)) + (hl && !state.hl ? " · " + h(tx.hlCount(hl)) : "") + '</span></div><div class="theme-body">' + body + "</div></section>";
  }

  function renderResults(from, to) {
    var tx = t();
    var lang = state.lang;
    var inScope = D.entries.filter(function (e) { return e.n >= from && e.n <= to && themeOk(e); });
    var visible = inScope.filter(admOk);
    var matches = visible.filter(hlOk);
    var hiddenAdm = state.adm ? 0 : inScope.filter(function (e) { return e.admin && !!e.action_en; }).length;
    var groups = {};
    var order = [];
    matches.forEach(function (e) {
      if (!groups[e.pillar]) { groups[e.pillar] = []; order.push(e.pillar); }
      groups[e.pillar].push(e);
    });
    order.sort(function (a, b) {
      return (groups[b][0].n - groups[a][0].n) || (PILLAR_ORDER[a] - PILLAR_ORDER[b]);
    });
    var majors = matches.filter(isTop).length;
    els.count.textContent = (state.hl ? tx.countHl(matches.length, order.length) : tx.count(matches.length, majors, order.length)) +
      (hiddenAdm ? " · " + tx.admHidden(hiddenAdm) : "");

    var notices = [];
    var outside = to < covStart || from > covEnd;
    if (!outside) {
      if (from < covStart) notices.push(tx.before(fmtDate(covStart, lang)));
      if (to > covEnd) notices.push(tx.after(fmtDate(covEnd, lang)));
    }
    els.notices.innerHTML = notices.map(function (n) { return '<p class="notice">' + h(n) + "</p>"; }).join("");

    if (outside || !matches.length) {
      var actions = '<button type="button" class="btn" data-act="all">' + h(tx.showAll) + "</button>";
      if (!outside && state.themes.length) actions = '<button type="button" class="btn" data-act="themes">' + h(tx.clearThemes) + "</button>" + actions;
      if (!outside && !state.adm && inScope.length > visible.length) actions = '<button type="button" class="btn" data-act="adm">' + h(tx.admShow) + "</button>" + actions;
      if (!outside && state.hl && visible.length) actions = '<button type="button" class="btn" data-act="hl">' + h(tx.allUpdates) + "</button>" + actions;
      els.results.innerHTML = '<div class="empty"><p class="empty-h">' + h(outside ? tx.outsideH : tx.emptyH) + '</p><p class="empty-t">' +
        h(outside ? tx.outsideT(fmtRange(covStart, covEnd, lang)) : tx.emptyT) + '</p><div class="empty-actions">' + actions + "</div></div>";
      els.results.querySelectorAll("[data-act]").forEach(function (b) {
        b.addEventListener("click", function () {
          var act = b.getAttribute("data-act");
          if (act === "themes") { state.themes = []; update(true); }
          else if (act === "hl") { state.hl = false; update(true); }
          else if (act === "adm") { state.adm = true; update(true); }
          else setPreset("all");
        });
      });
      return;
    }
    els.results.innerHTML = order.map(function (id) { return themeSection(id, groups[id]); }).join("");
  }

  function update(commit) {
    var tx = t();
    var r = resolve();
    var from = r[0], to = r[1];
    els.interval.textContent = fmtRange(from, to, state.lang);
    els.days.textContent = tx.days(to - from + 1);
    if (document.activeElement !== els.from) els.from.value = ds(from);
    if (document.activeElement !== els.to) els.to.value = ds(to);
    app.querySelectorAll(".preset").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-preset") === state.preset));
    });
    els.select.value = state.preset || "custom";
    els.hl.setAttribute("aria-checked", String(state.hl));
    els.adm.setAttribute("aria-checked", String(state.adm));
    renderChart(from, to);
    renderChips(from, to);
    renderResults(from, to);
    if (commit) writeHash();
  }

  function applyLang() {
    var lang = state.lang;
    document.documentElement.lang = lang;
    document.title = L[lang].title + " · Agnes";
    document.querySelectorAll("[data-l]").forEach(function (el) { el.hidden = el.getAttribute("data-l") !== lang; });
    document.querySelectorAll("[data-set-lang]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-set-lang") === lang));
    });
    document.querySelectorAll("a[data-xbase]").forEach(function (a) {
      a.setAttribute("href", a.getAttribute("data-xbase") + "#lang=" + lang);
    });
    buildPanel();
  }

  document.querySelectorAll("[data-set-lang]").forEach(function (b) {
    b.addEventListener("click", function () {
      var lang = b.getAttribute("data-set-lang");
      if (lang === state.lang) return;
      state.lang = lang;
      applyLang();
      update(true);
    });
  });

  app.addEventListener("click", function (ev) {
    var b = ev.target.closest(".rest-toggle");
    if (!b) return;
    var id = b.getAttribute("data-rest");
    var list = document.getElementById("rest-" + id);
    var open = b.getAttribute("aria-expanded") !== "true";
    expanded[id] = open;
    b.setAttribute("aria-expanded", String(open));
    list.hidden = !open;
    var n = list.children.length;
    b.querySelector(".rest-l").textContent = open ? t().less(n) : t().more(n);
  });

  var skip = document.querySelector(".skip");
  if (skip) skip.addEventListener("click", function (ev) {
    ev.preventDefault();
    if (els.results) els.results.focus();
  });

  window.addEventListener("hashchange", function () {
    var prevLang = state.lang;
    readHash();
    if (state.lang !== prevLang) applyLang();
    update(false);
  });

  readHash();
  applyLang();
  update(true);
  app.setAttribute("aria-busy", "false");
})();
