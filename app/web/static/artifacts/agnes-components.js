(function () {
  "use strict";

  if (window.AgnesComponents) { return; }

  var CONTRACT_VERSION = 1;
  var TABLE_ROW_LIMIT = 200;
  var MAX_TIMEOUT_MS = 2147483647;
  var DEFAULT_AT_RISK = 0.05;
  var DEFAULT_OFF_TRACK = 0.10;
  var NUMERIC_STRING = /^-?\d+(\.\d+)?([eE][+-]?\d+)?$/;

  var registry = [];
  var waiting = [];
  var inflight = new Map();
  var subscribed = false;
  var listening = false;
  var expiryTimer = null;
  var expiryAt = 0;

  var STYLE = [
    "agnes-kpi,agnes-table,agnes-chart,agnes-provenance{display:block;box-sizing:border-box;font-family:var(--agnes-font,var(--ds-font-body,inherit));color:var(--agnes-text,var(--ds-text,inherit))}",
    ".agnes-card{border:1px solid var(--agnes-border,var(--ds-border,#d0d5dd));border-radius:var(--agnes-radius,var(--ds-radius,8px));background:var(--agnes-surface,var(--ds-surface,transparent));padding:var(--agnes-pad,1rem)}",
    ".agnes-label{font-size:.85em;color:var(--agnes-muted,var(--ds-muted,#667085))}",
    ".agnes-value{font-size:2em;font-weight:600;line-height:1.2;font-variant-numeric:tabular-nums}",
    ".agnes-delta,.agnes-note{font-size:.85em;color:var(--agnes-muted,var(--ds-muted,#667085))}",
    ".agnes-badges{display:flex;flex-wrap:wrap;gap:.4rem;margin-top:.5rem}",
    ".agnes-badge{display:inline-block;font-size:.75em;padding:.1rem .5rem;border-radius:999px;border:1px solid currentColor}",
    ".agnes-status-on-track{color:var(--agnes-ok,#067647)}",
    ".agnes-status-at-risk{color:var(--agnes-warn,#b54708)}",
    ".agnes-status-off-track{color:var(--agnes-bad,#b42318)}",
    ".agnes-status-unknown{color:var(--agnes-muted,var(--ds-muted,#667085))}",
    ".agnes-chip-verified{color:var(--agnes-verified,#175cd3);border-style:double;border-width:3px}",
    ".agnes-chip-unverified{color:var(--agnes-muted,var(--ds-muted,#667085));border-style:dashed}",
    ".agnes-chip-lapsed{color:var(--agnes-warn,#b54708);border-style:dashed}",
    "agnes-table table{border-collapse:collapse;width:100%}",
    "agnes-table th,agnes-table td{padding:.35rem .6rem;border-bottom:1px solid var(--agnes-border,var(--ds-border,#d0d5dd));text-align:left}",
    "agnes-table th.agnes-num,agnes-table td.agnes-num{text-align:right;font-variant-numeric:tabular-nums}",
    ".agnes-chart-box{position:relative;height:var(--agnes-chart-height,320px)}",
    "agnes-provenance dl{margin:0;display:grid;grid-template-columns:max-content 1fr;gap:.2rem .8rem}",
    "agnes-provenance dt{color:var(--agnes-muted,var(--ds-muted,#667085))}",
    "agnes-provenance dd{margin:0}"
  ].join("\n");

  function installStyle() {
    if (document.getElementById("agnes-components-style")) { return; }
    var style = document.createElement("style");
    style.id = "agnes-components-style";
    style.textContent = STYLE;
    (document.head || document.documentElement).appendChild(style);
  }

  function node(tag, className, text) {
    var el = document.createElement(tag);
    if (className) { el.className = className; }
    if (text !== undefined && text !== null) { el.textContent = String(text); }
    return el;
  }

  function attr(el, name) {
    var value = el.getAttribute(name);
    return value === null ? "" : value.trim();
  }

  function csv(value) {
    if (!value) { return []; }
    return value.split(",").map(function (part) { return part.trim(); });
  }

  function toNumber(value) {
    if (typeof value === "number") { return isFinite(value) ? value : null; }
    if (typeof value === "string" && NUMERIC_STRING.test(value.trim())) {
      var parsed = Number(value);
      return isFinite(parsed) ? parsed : null;
    }
    return null;
  }

  function optionalNumber(text) {
    if (text === "") { return { present: false, value: null, valid: true }; }
    var parsed = toNumber(text);
    return { present: true, value: parsed, valid: parsed !== null };
  }

  function thresholdOf(el, name, fallback) {
    var text = attr(el, name);
    if (text === "") { return fallback; }
    var parsed = toNumber(text);
    return parsed === null ? NaN : parsed;
  }

  function formatNumber(value, format, unit) {
    try {
      if (format === "percent") {
        return new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1 }).format(value);
      }
      if (format === "currency" && /^[A-Za-z]{3}$/.test(unit)) {
        return new Intl.NumberFormat(undefined, { style: "currency", currency: unit.toUpperCase() }).format(value);
      }
      return new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
    } catch (err) {
      return String(value);
    }
  }

  function displayValue(value, format, unit) {
    var text = formatNumber(value, format, unit);
    var suffix = unit && format !== "currency" && format !== "percent" ? " " + unit : "";
    return text + suffix;
  }

  function formatTime(iso) {
    var parsed = iso ? new Date(iso) : null;
    if (!parsed || isNaN(parsed.getTime())) { return "unknown"; }
    return parsed.toLocaleString();
  }

  function normalise(body) {
    if (!body || !Array.isArray(body.columns)) {
      return { ok: false, columns: [], rows: [], truncated: false, verification: null, refreshedAt: null, reason: "Data unavailable" };
    }
    return {
      ok: true,
      columns: body.columns.map(function (column) {
        return column && typeof column === "object" ? String(column.name) : String(column);
      }),
      rows: Array.isArray(body.rows) ? body.rows : [],
      truncated: !!body.truncated,
      verification: body.verification || null,
      refreshedAt: body.refreshed_at || null,
      reason: null
    };
  }

  function fetchQuery(name) {
    if (!name) { return Promise.resolve(normalise(null)); }
    if (!inflight.has(name)) {
      var pending = new Promise(function (resolve) {
        try {
          window.Agnes.data(name).then(function (body) { resolve(normalise(body)); }, function () { resolve(normalise(null)); });
        } catch (err) {
          resolve(normalise(null));
        }
      });
      inflight.set(name, pending);
      var release = function () { if (inflight.get(name) === pending) { inflight.delete(name); } };
      pending.then(release, release);
    }
    return inflight.get(name);
  }

  function singleNumber(result, column, subject) {
    if (!result.ok) { return { value: null, reason: result.reason }; }
    var index = column ? result.columns.indexOf(column) : -1;
    if (index < 0) { return { value: null, reason: subject + " column is missing" }; }
    if (result.truncated) { return { value: null, reason: "Result is truncated" }; }
    if (result.rows.length === 0) { return { value: null, reason: "Query returned no rows" }; }
    if (result.rows.length > 1) { return { value: null, reason: "Query returned more than one row" }; }
    var value = toNumber(result.rows[0][index]);
    if (value === null) { return { value: null, reason: subject + " is not a number" }; }
    return { value: value, reason: null };
  }

  function computeStatus(value, target, direction, atRisk, offTrack) {
    var unknown = { key: "unknown", text: "Unknown", delta: null };
    if (value === null || target === null || !(target > 0)) { return unknown; }
    if (!(atRisk > 0) || !(offTrack > atRisk)) { return unknown; }
    var delta = (value - target) / target;
    var shortfall = direction === "lower" ? delta : -delta;
    var key = shortfall < atRisk ? "on-track" : shortfall < offTrack ? "at-risk" : "off-track";
    var text = key === "on-track" ? "On track" : key === "at-risk" ? "At risk" : "Off track";
    return { key: key, text: text, delta: delta };
  }

  function verificationExpired(verification) {
    var expires = verification && verification.expires_at ? Date.parse(verification.expires_at) : NaN;
    return !isNaN(expires) && expires <= Date.now();
  }

  function chipFor(verification) {
    var status = verification && verification.status;
    if (status === "verified" && verificationExpired(verification)) { return { key: "lapsed", text: "Lapsed" }; }
    if (status === "verified") { return { key: "verified", text: "Verified number" }; }
    if (status === "lapsed") { return { key: "lapsed", text: "Lapsed" }; }
    return { key: "unverified", text: "Not verified" };
  }

  function refreshAll() {
    registry.slice().forEach(function (el) { el.update(); });
  }

  function scheduleExpiry(verification) {
    var expires = verification && verification.status === "verified" && verification.expires_at
      ? Date.parse(verification.expires_at) : NaN;
    if (isNaN(expires) || expires <= Date.now()) { return; }
    if (expiryTimer && expiryAt <= expires) { return; }
    if (expiryTimer) { window.clearTimeout(expiryTimer); }
    expiryAt = expires;
    expiryTimer = window.setTimeout(function () {
      expiryTimer = null;
      expiryAt = 0;
      registry.slice().forEach(function (el) { el.redraw(); });
      inflight = new Map();
      refreshAll();
    }, Math.min(expires - Date.now() + 250, MAX_TIMEOUT_MS));
  }

  function subscribe() {
    if (subscribed) { return; }
    subscribed = true;
    window.Agnes.components = window.AgnesComponents;
    var initial = true;
    window.Agnes.onData(function () {
      if (initial) { return; }
      inflight = new Map();
      refreshAll();
    });
    initial = false;
  }

  function agnesReady() {
    return !!(window.Agnes && typeof window.Agnes.onData === "function" && typeof window.Agnes.data === "function");
  }

  function settleWaiting() {
    var batch = waiting;
    waiting = [];
    var ready = agnesReady();
    if (ready) { subscribe(); }
    batch.forEach(function (done) { done(ready); });
  }

  function whenReady() {
    if (agnesReady()) {
      subscribe();
      return Promise.resolve(true);
    }
    if (document.readyState !== "loading") { return Promise.resolve(false); }
    return new Promise(function (resolve) {
      waiting.push(resolve);
      if (listening) { return; }
      listening = true;
      document.addEventListener("agnes:data", settleWaiting, { once: true });
      document.addEventListener("DOMContentLoaded", settleWaiting, { once: true });
    });
  }

  function define(tag, queryNames, render, teardown) {
    window.customElements.define(tag, class extends HTMLElement {
      connectedCallback() {
        installStyle();
        if (registry.indexOf(this) < 0) { registry.push(this); }
        this.update();
      }

      disconnectedCallback() {
        var index = registry.indexOf(this);
        if (index >= 0) { registry.splice(index, 1); }
        if (teardown) { teardown(this); }
      }

      update() {
        var self = this;
        var ticket = (this._ticket || 0) + 1;
        this._ticket = ticket;
        var boundQuery = attr(this, "query").slice(0, 64);
        if (boundQuery) { this.setAttribute("data-agnes-query", boundQuery); }
        if (!this._rendered) { this.setAttribute("aria-busy", "true"); }
        whenReady().then(function (available) {
          var names = queryNames(self);
          if (!available) { return names.map(function () { return normalise(null); }); }
          return Promise.all(names.map(fetchQuery));
        }).then(function (results) {
          if (self._ticket !== ticket || registry.indexOf(self) < 0) { return; }
          self._rendered = true;
          self._results = results;
          self.removeAttribute("aria-busy");
          render(self, results);
        });
      }

      redraw() {
        if (this._results) { render(this, this._results); }
      }
    });
  }

  function replace(el, child) {
    while (el.firstChild) { el.removeChild(el.firstChild); }
    el.appendChild(child);
  }

  function renderKpi(el, results) {
    var valueResult = results[0];
    var format = attr(el, "format");
    var unit = attr(el, "unit");
    var direction = attr(el, "direction") === "lower" ? "lower" : "higher";
    var literal = optionalNumber(attr(el, "target"));
    var targetQuery = attr(el, "target-query");
    var atRisk = thresholdOf(el, "at-risk", DEFAULT_AT_RISK);
    var offTrack = thresholdOf(el, "off-track", DEFAULT_OFF_TRACK);

    var measured = singleNumber(valueResult, attr(el, "value"), "Value");
    var hasTarget = literal.present || !!targetQuery;
    var target = null;
    var reason = measured.reason;
    if (literal.present && targetQuery) {
      reason = "Target and target-query are mutually exclusive";
    } else if (literal.present) {
      if (literal.valid) { target = literal.value; } else if (!reason) { reason = "Target is not a number"; }
    } else if (targetQuery) {
      var resolved = singleNumber(results[1], attr(el, "target-value"), "Target");
      target = resolved.value;
      if (!reason) { reason = resolved.reason; }
    }
    if (hasTarget && !reason && !(target > 0)) { reason = "Target must be greater than zero"; }
    if (hasTarget && !reason && !(atRisk > 0 && offTrack > atRisk)) { reason = "Thresholds are invalid"; }

    var card = node("div", "agnes-card");
    var label = attr(el, "label");
    if (label) { card.appendChild(node("div", "agnes-label", label)); }
    card.appendChild(node("div", "agnes-value", measured.value === null ? "—" : displayValue(measured.value, format, unit)));

    var badges = node("div", "agnes-badges");
    if (hasTarget) {
      var status = reason
        ? computeStatus(null, null, direction, 0, 0)
        : computeStatus(measured.value, target, direction, atRisk, offTrack);
      if (status.delta !== null) {
        var sign = status.delta > 0 ? "+" : "";
        card.appendChild(node("div", "agnes-delta",
          sign + (status.delta * 100).toFixed(1) + "% vs target " + displayValue(target, format, unit)));
      }
      var statusBadge = node("span", "agnes-badge agnes-status-" + status.key, status.text);
      statusBadge.title = "Assessment against the author's target, not a verification";
      badges.appendChild(statusBadge);
    }
    if (reason) { card.appendChild(node("div", "agnes-note", reason)); }
    var chip = chipFor(valueResult.verification);
    var chipBadge = node("span", "agnes-badge agnes-chip-" + chip.key, chip.text);
    chipBadge.title = "Whether the number comes from an approved metric";
    badges.appendChild(chipBadge);
    card.appendChild(badges);
    replace(el, card);
    scheduleExpiry(valueResult.verification);
  }

  function renderTable(el, results) {
    var result = results[0];
    var wrap = node("div", "agnes-card");
    if (!result.ok) {
      wrap.appendChild(node("div", "agnes-note", result.reason));
      replace(el, wrap);
      return;
    }
    var requested = csv(attr(el, "columns"));
    var columns = requested.length ? requested : result.columns;
    var labels = csv(attr(el, "labels"));
    var indexes = columns.map(function (column) { return result.columns.indexOf(column); });
    var keyIndex = attr(el, "key") ? result.columns.indexOf(attr(el, "key")) : -1;
    var shown = result.rows.slice(0, TABLE_ROW_LIMIT);
    var numeric = indexes.map(function (index) {
      return index >= 0 && shown.length > 0 && shown.every(function (row) {
        return row[index] === null || row[index] === undefined || toNumber(row[index]) !== null;
      });
    });
    var table = node("table");
    var head = node("tr");
    columns.forEach(function (column, i) {
      head.appendChild(node("th", numeric[i] ? "agnes-num" : "", labels[i] || column));
    });
    var thead = node("thead");
    thead.appendChild(head);
    table.appendChild(thead);
    var body = node("tbody");
    shown.forEach(function (row) {
      var tr = node("tr");
      var rowKey = keyIndex >= 0 && row[keyIndex] !== null && row[keyIndex] !== undefined ? String(row[keyIndex]) : "";
      if (rowKey && rowKey.length <= 200) { tr.setAttribute("data-agnes-key", rowKey); }
      indexes.forEach(function (index, i) {
        var raw = index >= 0 ? row[index] : null;
        var text = raw === null || raw === undefined ? "" : numeric[i] ? formatNumber(toNumber(raw), "number", "") : String(raw);
        tr.appendChild(node("td", numeric[i] ? "agnes-num" : "", text));
      });
      body.appendChild(tr);
    });
    table.appendChild(body);
    wrap.appendChild(table);
    if (result.rows.length > TABLE_ROW_LIMIT) {
      wrap.appendChild(node("div", "agnes-note", "Showing the first " + TABLE_ROW_LIMIT + " of " + result.rows.length + " rows"));
    }
    if (result.truncated) {
      wrap.appendChild(node("div", "agnes-note", "Truncated: the query has more rows than were returned"));
    }
    replace(el, wrap);
  }

  function chartColor(i) {
    var value = window.getComputedStyle(document.documentElement).getPropertyValue("--ds-chart-" + (i + 1)).trim();
    if (value) { return value; }
    var fallback = ["#175cd3", "#067647", "#b54708", "#7a5af8", "#b42318", "#0e9384"];
    return fallback[i % fallback.length];
  }

  function destroyChart(el) {
    if (el._chart) { el._chart.destroy(); el._chart = null; }
  }

  function renderChart(el, results) {
    destroyChart(el);
    var result = results[0];
    var wrap = node("div", "agnes-card");
    var type = attr(el, "type") === "bar" ? "bar" : "line";
    var seriesColumn = attr(el, "series");
    var xi = result.columns.indexOf(attr(el, "x"));
    var yi = result.columns.indexOf(attr(el, "y"));
    var si = seriesColumn ? result.columns.indexOf(seriesColumn) : -1;
    if (!result.ok || xi < 0 || yi < 0 || (seriesColumn && si < 0)) {
      wrap.appendChild(node("div", "agnes-note", result.ok ? "Chart columns are missing from the result" : result.reason));
      replace(el, wrap);
      return;
    }
    if (typeof window.Chart !== "function") {
      wrap.appendChild(node("div", "agnes-note", "The chart library is not loaded"));
      replace(el, wrap);
      return;
    }
    var labels = [];
    var seriesNames = [];
    var cells = {};
    result.rows.forEach(function (row) {
      var x = String(row[xi]);
      var s = si >= 0 ? String(row[si]) : attr(el, "y");
      if (labels.indexOf(x) < 0) { labels.push(x); }
      if (seriesNames.indexOf(s) < 0) { seriesNames.push(s); }
      cells[s + "\u0000" + x] = toNumber(row[yi]);
    });
    var datasets = seriesNames.map(function (name, i) {
      return {
        label: name,
        data: labels.map(function (x) {
          var cell = cells[name + "\u0000" + x];
          return cell === undefined ? null : cell;
        }),
        borderColor: chartColor(i),
        backgroundColor: chartColor(i)
      };
    });
    var box = node("div", "agnes-chart-box");
    var canvas = node("canvas");
    box.appendChild(canvas);
    wrap.appendChild(box);
    if (result.truncated) {
      wrap.appendChild(node("div", "agnes-note", "Truncated: the query has more rows than were returned"));
    }
    replace(el, wrap);
    el._chart = new window.Chart(canvas, {
      type: type,
      data: { labels: labels, datasets: datasets },
      options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: seriesNames.length > 1 } } }
    });
  }

  function renderProvenance(el, results) {
    var result = results[0];
    var verification = result.verification;
    var chip = chipFor(verification);
    var list = node("dl");
    function row(term, detail) {
      list.appendChild(node("dt", null, term));
      list.appendChild(node("dd", null, detail));
    }
    row("Data as of", formatTime(verification && verification.data_as_of ? verification.data_as_of : result.refreshedAt));
    row("Status", chip.text + (verification && verification.reason ? " (" + String(verification.reason).replace(/_/g, " ") + ")" : ""));
    if (verification && verification.status === "verified") {
      if (verification.metric_name) { row("Metric", verification.metric_name); }
      if (verification.approved_by_email) { row("Approved by", verification.approved_by_email); }
    }
    var wrap = node("div", "agnes-card");
    wrap.appendChild(list);
    var share = window.Agnes && window.Agnes.share;
    if (share) {
      var link = node("a", null, "Check numbers");
      link.href = "/p/" + encodeURIComponent(share) + "/numbers";
      if (window.parent === window) {
        link.target = "_top";
      } else if (inDock()) {
        link.target = "_top";
        link.addEventListener("click", function (event) {
          event.preventDefault();
          window.parent.postMessage({ type: "open-numbers" }, "*");
        });
      } else {
        link.target = "_blank";
        link.rel = "noopener";
      }
      var line = node("div", "agnes-note");
      line.appendChild(link);
      wrap.appendChild(line);
    }
    replace(el, wrap);
    scheduleExpiry(verification);
  }

  function inDock() {
    try { return new URLSearchParams(window.location.search).get("ask") === "1"; } catch (err) { return false; }
  }

  function queryOf(el) { return [attr(el, "query")]; }

  window.AgnesComponents = { version: CONTRACT_VERSION };

  define("agnes-kpi", function (el) { return [attr(el, "query"), attr(el, "target-query")]; }, renderKpi);
  define("agnes-table", queryOf, renderTable);
  define("agnes-chart", queryOf, renderChart, destroyChart);
  define("agnes-provenance", queryOf, renderProvenance);
})();
