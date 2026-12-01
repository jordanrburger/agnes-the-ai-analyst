(function () {
  "use strict";

  if (window.AgnesComponents) { return; }

  var CONTRACT_VERSION = 1;
  var TABLE_ROW_LIMIT = 200;
  var MAX_TIMEOUT_MS = 2147483647;
  var DEFAULT_AT_RISK = 0.05;
  var DEFAULT_OFF_TRACK = 0.10;
  var OPTIONS_LIMIT = 200;
  var NOT_APPLICABLE = {
    filter_not_allowed: true,
    not_filterable: true,
    time_range_not_allowed: true,
    filters_not_allowed: true,
    params_not_allowed: true,
    unexpected_parameter: true
  };
  var ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
  var LIMIT_CODES = {
    budget_exhausted: true,
    filtered_runs_quota_exhausted: true,
    refresh_quota_exhausted: true,
    filtered_cache_full: true
  };
  var STILL_RUNNING_MS = 15000;
  var NUMERIC_STRING = /^-?\d+(\.\d+)?([eE][+-]?\d+)?$/;
  var PARAM_OPTIONS_LIMIT = 5000;
  var SEARCH_THRESHOLD = 6;
  var SEARCH_SHOWN = 200;
  var MAX_LIST_ITEMS = 100;
  var MAX_PARAMS_BYTES = 4096;
  var UNSENDABLE = /[\u0000-\u001f\u007f\\]/;

  var registry = [];
  var waiting = [];
  var inflight = new Map();
  var subscribed = false;
  var dataFingerprint = null;
  var TICKING_FIELDS = { stale_seconds: true, auto_refresh_due: true };
  var listening = false;
  var expiryTimer = null;
  var expiryAt = 0;
  var reportRange = null;
  var reportParams = {};
  var reportTypes = {};
  var paramFilters = [];
  var paramSubscribed = false;

  var STYLE = [
    "agnes-filter,agnes-time-filter{display:inline-block;margin:0 1rem 1rem 0;font-family:var(--agnes-font,var(--ds-font-body,inherit));color:var(--agnes-text,var(--ds-text,inherit))}",
    "agnes-filter[hidden],agnes-time-filter[hidden]{display:none}",
    ".agnes-filter-box{display:flex;flex-wrap:wrap;align-items:center;gap:.4rem}",
    ".agnes-filter-box label{display:flex;flex-direction:column;gap:.2rem;font-size:.85em;color:var(--agnes-muted,var(--ds-muted,#667085))}",
    ".agnes-range-custom{display:flex;flex-wrap:wrap;align-items:flex-end;gap:.4rem}",
    ".agnes-range-custom[hidden]{display:none}",
    ".agnes-filter-box .agnes-filter-option{flex-direction:row;align-items:center;gap:.4rem;font-size:1em;color:inherit}",
    ".agnes-filter-list{display:flex;flex-direction:column;gap:.15rem;max-height:16rem;overflow:auto;min-width:12rem;padding:.25rem 0}",
    ".agnes-filter-stack{display:flex;flex-direction:column;gap:.3rem}",
    "agnes-kpi,agnes-table,agnes-chart,agnes-provenance{display:block;box-sizing:border-box;min-width:min(100%,var(--agnes-component-min,10rem));max-width:100%;font-family:var(--agnes-font,var(--ds-font-body,inherit));color:var(--agnes-text,var(--ds-text,inherit))}",
    ".agnes-card{border:1px solid var(--agnes-border,var(--ds-border,#d0d5dd));border-radius:var(--agnes-radius,var(--ds-radius,8px));background:var(--agnes-surface,var(--ds-surface,transparent));padding:var(--agnes-pad,1rem)}",
    ".agnes-label{font-size:.85em;color:var(--agnes-muted,var(--ds-muted,#667085))}",
    ".agnes-value{font-size:var(--agnes-value-size,clamp(1.35em,4vw,2em));font-weight:600;line-height:1.2;font-variant-numeric:tabular-nums;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;word-break:keep-all;overflow-wrap:normal}",
    ".agnes-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,var(--agnes-grid-min,14rem)),1fr));gap:var(--agnes-grid-gap,1rem);margin-bottom:var(--agnes-grid-gap,1rem)}",
    ".agnes-delta,.agnes-note{font-size:.85em;color:var(--agnes-muted,var(--ds-muted,#667085))}",
    ".agnes-badges{display:flex;flex-wrap:wrap;gap:.4rem;margin-top:.5rem}",
    ".agnes-badge{display:inline-block;font-size:.75em;padding:.1rem .5rem;border-radius:999px;border:1px solid currentColor}",
    ".agnes-status-on-track{color:var(--agnes-ok,#067647)}",
    ".agnes-status-at-risk{color:var(--agnes-warn,#b54708)}",
    ".agnes-status-off-track{color:var(--agnes-bad,#b42318)}",
    ".agnes-status-unknown{color:var(--agnes-muted,var(--ds-muted,#667085))}",
    ".agnes-chip-verified{color:var(--agnes-verified,#175cd3);border-style:double;border-width:3px}",
    ".agnes-chip-verified-narrowed{color:var(--agnes-verified,#175cd3);border-style:solid;border-width:2px}",
    ".agnes-chip-unverified{color:var(--agnes-muted,var(--ds-muted,#667085));border-style:dashed}",
    ".agnes-chip-lapsed{color:var(--agnes-warn,#b54708);border-style:dashed}",
    "agnes-table{overflow-x:auto}",
    "agnes-table table{border-collapse:collapse;width:100%}",
    "agnes-table th,agnes-table td{padding:.35rem .6rem;border-bottom:1px solid var(--agnes-border,var(--ds-border,#d0d5dd));text-align:left}",
    "agnes-table th.agnes-num,agnes-table td.agnes-num{text-align:right;font-variant-numeric:tabular-nums}",
    ".agnes-chart-box{position:relative;height:var(--agnes-chart-height,320px);width:100%;max-width:100%;min-width:0;overflow:hidden}",
    ".agnes-chart-box canvas{max-width:100%}",
    "agnes-provenance dl{margin:0;display:grid;grid-template-columns:fit-content(45%) minmax(0,1fr);gap:.2rem .8rem}",
    "agnes-provenance dt{color:var(--agnes-muted,var(--ds-muted,#667085))}",
    "agnes-provenance dd{margin:0;overflow-wrap:anywhere}",
    "agnes-action{display:inline-block;margin:0 1rem 1rem 0}",
    ".agnes-action-link{display:inline-block;padding:.45rem .9rem;border:1px solid var(--agnes-border,var(--ds-border,#d0d5dd));border-radius:var(--agnes-radius,var(--ds-radius,8px));font:inherit;font-weight:600;text-decoration:none;color:var(--agnes-text,var(--ds-text,inherit))}"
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

  function paramsOf(selection) {
    return (selection && selection.params) || {};
  }

  function canonical(selection) {
    if (!selection) { return ""; }
    var dims = Object.keys(selection.filters).sort();
    var params = paramsOf(selection);
    var names = Object.keys(params).sort();
    if (!dims.length && !selection.range && !names.length) { return ""; }
    return JSON.stringify({
      f: dims.map(function (dim) { return [dim, selection.filters[dim].slice().sort()]; }),
      r: selection.range || null,
      p: names.map(function (name) { return [name, params[name]]; })
    });
  }

  function entryInfo(name) {
    return typeof window.Agnes.query === "function" ? window.Agnes.query(name) : null;
  }

  function rangeOf(info) {
    if (!info || !Array.isArray(info.parameters)) { return null; }
    var found = {};
    info.parameters.forEach(function (param) {
      if (param && param.type === "date" && (param.name === "from" || param.name === "to")) { found[param.name] = param; }
    });
    return found.from && found.to ? found : null;
  }

  function declaredParam(info, name) {
    if (!info || !Array.isArray(info.parameters)) { return null; }
    for (var i = 0; i < info.parameters.length; i++) {
      var param = info.parameters[i];
      if (param && param.name === name) { return param; }
    }
    return null;
  }

  function isListType(type) {
    return /\[\]$/.test(String(type));
  }

  function valueText(value) {
    if (Array.isArray(value)) { return value.length ? value.map(String).join(", ") : "all"; }
    return String(value);
  }

  function allowsRange(info) {
    if (!info) { return true; }
    if (Array.isArray(info.parameters)) { return !!rangeOf(info); }
    return !Array.isArray(info.reader_filters) || !!info.reader_time_range;
  }

  function takesRange(info) {
    return !!rangeOf(info) || !!(info && info.reader_time_range);
  }

  function shiftDay(iso, days) {
    var parts = iso.split("-").map(Number);
    return new Date(Date.UTC(parts[0], parts[1] - 1, parts[2] + days)).toISOString().slice(0, 10);
  }

  function rangeText(range) {
    if (!range) { return ""; }
    if (range.last_days) { return "last " + range.last_days + " days"; }
    return range.from + " to " + range.to;
  }

  function runOptions(name, selection) {
    var options = {};
    var params = {};
    if (Object.keys(selection.filters).length) { options.filters = selection.filters; }
    var range = selection.range;
    if (range) {
      if (Array.isArray((entryInfo(name) || {}).parameters)) {
        if (range.last_days) {
          params.from = { days_ago: range.last_days };
          params.to = { days_ago: 1 };
        } else {
          params.from = range.from;
          params.to = range.to;
        }
      } else {
        options.time_range = range.last_days ? { last_days: range.last_days } : { from: range.from, to: shiftDay(range.to, 1) };
      }
    }
    var chosen = paramsOf(selection);
    Object.keys(chosen).forEach(function (key) { params[key] = chosen[key]; });
    if (Object.keys(params).length) { options.params = params; }
    return options;
  }

  function effective(name, selection) {
    if (!selection) { return selection; }
    var info = entryInfo(name);
    var dropRange = !!(selection.range && selection.range.report && !takesRange(info));
    var reportNames = selection.reportNames || {};
    var params = paramsOf(selection);
    var dropped = Object.keys(params).filter(function (key) { return reportNames[key] && !declaredParam(info, key); });
    if (!dropRange && !dropped.length) { return selection; }
    var kept = {};
    Object.keys(params).forEach(function (key) {
      if (dropped.indexOf(key) < 0) { kept[key] = params[key]; }
    });
    var range = dropRange ? null : selection.range;
    if (!Object.keys(selection.filters).length && !range && !Object.keys(kept).length) { return null; }
    return { filters: selection.filters, range: range, params: kept, reportNames: reportNames };
  }

  function failure(error, filtered, explained, selection) {
    var code = (error && error.code) || null;
    var reason = "Data unavailable";
    if (code === ROW_CAP || code === TOO_LARGE) {
      reason = (error && typeof error.message === "string" && error.message) || ROW_CAP_TEXT;
    } else if (filtered) {
      if (explained) {
        reason = explained;
      } else if (NOT_APPLICABLE[code]) {
        reason = "Filter not applicable";
      } else if (LIMIT_CODES[code]) {
        reason = "Filter limit reached, try again later";
      } else if (code === "time_range_outside_entry") {
        reason = "Selected period is outside this report's period";
      } else if (code === "parameter_out_of_range" && selection && selection.range && !Object.keys(paramsOf(selection)).length) {
        reason = "That period is outside the dates this report allows. Pick a shorter range.";
      } else if (code === "invalid_parameter_value") {
        reason = "That choice cannot be used in this report. Pick another value.";
      } else if (code === "parameter_out_of_range" || code === "parameter_not_allowed") {
        reason = "That choice is outside what this report allows. Pick another value.";
      } else if (code === "run_timeout") {
        reason = "These numbers are taking too long to compute. Try this selection again later.";
      } else {
        reason = "Filtered numbers are unavailable";
      }
    }
    return {
      ok: false, columns: [], rows: [], truncated: false, verification: null, refreshedAt: null,
      reason: reason, filtered: !!filtered, notApplicable: !!NOT_APPLICABLE[code], echo: null, resultId: null,
      rowCap: code === ROW_CAP
    };
  }

  var ROW_CAP = "row_cap_exceeded";
  var TOO_LARGE = "result_too_large";
  var ROW_CAP_TEXT = "This query returns more rows than live data allows, so no numbers are shown.";

  function capped(error) {
    return !!(error && error.code === ROW_CAP);
  }

  function describeSelection(selection, echo) {
    if (!selection || !echo) { return ""; }
    var parts = [];
    Object.keys(selection.filters).sort().forEach(function (dim) {
      var values = echo.filters && echo.filters[dim];
      if (Array.isArray(values)) {
        parts.push(dim + ": " + (values.length ? values.join(", ") : "no matching values"));
      }
    });
    Object.keys(paramsOf(selection)).sort().forEach(function (key) {
      if (echo.params && Object.prototype.hasOwnProperty.call(echo.params, key)) {
        parts.push(key + ": " + valueText(echo.params[key]));
      }
    });
    if (selection.range && echo.time_range && ISO_DATE.test(echo.time_range.to)) {
      parts.push("period: " + echo.time_range.from + " to " + shiftDay(echo.time_range.to, -1));
    } else if (selection.range && echo.params && echo.params.from && echo.params.to) {
      parts.push("period: " + echo.params.from + " to " + echo.params.to);
    }
    return parts.join("; ");
  }

  var PENDING_RESULT = { ok: false, pending: true, columns: [], rows: [], truncated: false, verification: null, refreshedAt: null, reason: null };

  function normalise(body) {
    if (!body || !Array.isArray(body.columns)) {
      return { ok: false, columns: [], rows: [], truncated: false, verification: null, refreshedAt: null, reason: "Data unavailable" };
    }
    if (body.columns.length === 0 && !(body.row_count > 0) && !(Array.isArray(body.rows) && body.rows.length) && typeof body.last_error === "string" && body.last_error) {
      var withheld = /^[a-z0-9_]+$/.test(body.last_error) ? body.last_error.replace(/_/g, " ") : body.last_error;
      return {
        ok: false, columns: [], rows: [], truncated: false,
        verification: body.verification || null, refreshedAt: body.refreshed_at || null,
        reason: withheld.charAt(0).toUpperCase() + withheld.slice(1)
      };
    }
    return {
      echo: body.filters_echo || null,
      resultId: body.filters_echo ? body.result_id || null : null,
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

  function datasetResult(name) {
    var value;
    try {
      value = window.Agnes && typeof window.Agnes.dataset === "function" ? window.Agnes.dataset(name) : undefined;
    } catch (err) {
      value = undefined;
    }
    if (!Array.isArray(value)) {
      return { ok: false, columns: [], rows: [], truncated: false, verification: null, refreshedAt: null, reason: "Dataset " + name + " is not available" };
    }
    var columns = [];
    value.forEach(function (row) {
      if (row && typeof row === "object" && !Array.isArray(row)) {
        Object.keys(row).forEach(function (key) { if (columns.indexOf(key) < 0) { columns.push(key); } });
      }
    });
    var rows = value.map(function (row) {
      return columns.map(function (column) {
        var cell = row && typeof row === "object" ? row[column] : undefined;
        return cell === undefined ? null : cell;
      });
    });
    return { ok: true, columns: columns, rows: rows, truncated: false, verification: null, refreshedAt: null, reason: null };
  }

  function titleCase(dim) {
    var text = String(dim).replace(/[_-]+/g, " ").trim();
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  function refusalText(subject, reason) {
    if (reason === "owner_disallowed") { return subject + " filtering is disabled by the metric owner"; }
    if (reason === "entry_not_opted_in") { return "This report does not offer " + subject + " filtering for this number"; }
    return "This number does not support " + subject + " filtering";
  }

  function calendarDay(text) {
    var parts = text.split("-").map(Number);
    var day = new Date(0);
    day.setUTCFullYear(parts[0], parts[1] - 1, parts[2]);
    return parts[0] >= 1 && day.getUTCFullYear() === parts[0] && day.getUTCMonth() === parts[1] - 1 && day.getUTCDate() === parts[2];
  }

  function fitsType(type, value) {
    if (type === "string") { return typeof value === "string"; }
    if (type === "int") { return Number.isSafeInteger(value); }
    if (type === "float") { return typeof value === "number" && isFinite(value); }
    if (type === "bool") { return typeof value === "boolean"; }
    if (type === "date") { return typeof value === "string" && ISO_DATE.test(value) && calendarDay(value); }
    return false;
  }

  function fitsDeclaration(spec, value) {
    var type = String(spec.type);
    if (isListType(type)) {
      var element = type.replace(/\[\]$/, "");
      return Array.isArray(value) && value.every(function (member) { return fitsType(element, member); });
    }
    return !Array.isArray(value) && fitsType(type, value);
  }

  function selectionRefused(name, selection) {
    var entry = entryInfo(name);
    var params = paramsOf(selection);
    var chosen = Object.keys(params);
    if (entry && Array.isArray(entry.parameters)) {
      var named = Object.keys(selection.filters);
      if (named.length) { return "This number does not support " + titleCase(named[0]) + " filtering"; }
      var fromReport = selection.reportNames || {};
      for (var p = 0; p < chosen.length; p++) {
        var spec = declaredParam(entry, chosen[p]);
        var mismatched = spec && fromReport[chosen[p]] && reportTypes[chosen[p]] && String(spec.type) !== reportTypes[chosen[p]];
        if (!spec || mismatched || !fitsDeclaration(spec, params[chosen[p]])) {
          return "This number does not support " + titleCase(chosen[p]) + " filtering";
        }
      }
      return selection.range && !rangeOf(entry) ? "This number does not support Period filtering" : "";
    }
    if (entry && chosen.length) { return "This number does not support " + titleCase(chosen[0]) + " filtering"; }
    if (!entry || !Array.isArray(entry.reader_filters)) { return ""; }
    var reasons = entry.reader_filter_reasons || {};
    var dims = Object.keys(selection.filters);
    for (var i = 0; i < dims.length; i++) {
      if (entry.reader_filters.indexOf(dims[i]) < 0) {
        return refusalText(titleCase(dims[i]), reasons[dims[i]] || "not_a_contract_dimension");
      }
    }
    if (selection.range && !entry.reader_time_range) {
      return refusalText("Period", entry.reader_time_range_reason || "not_a_contract_dimension");
    }
    return "";
  }

  function fetchQuery(name, selection) {
    if (!name) { return Promise.resolve(normalise(null)); }
    selection = effective(name, selection);
    var canon = canonical(selection);
    var refusal = canon ? selectionRefused(name, selection) : "";
    if (refusal) {
      var refused = failure({ code: "filter_not_allowed" }, true, refusal);
      return Promise.resolve(refused);
    }
    var key = canon ? name + "\u0000" + canon : name;
    if (!inflight.has(key)) {
      var pending = new Promise(function (resolve) {
        try {
          if (canon && typeof window.Agnes.run !== "function") {
            resolve(failure(null, true));
            return;
          }
          var request = canon ? window.Agnes.run(name, runOptions(name, selection)) : window.Agnes.data(name);
          request.then(
            function (body) { resolve(normalise(body)); },
            function (error) { resolve(canon || capped(error) ? failure(error, !!canon, null, selection) : normalise(null)); }
          );
        } catch (err) {
          resolve(canon ? failure(err, true, null, selection) : normalise(null));
        }
      });
      var release = function () {
        if (inflight.get(key) === pending) { inflight.delete(key); }
      };
      pending.then(release, release);
      inflight.set(key, pending);
    }
    return inflight.get(key);
  }

  function singleNumber(result, column, subject) {
    if (!result.ok) { return { value: null, reason: result.reason }; }
    var index = column ? result.columns.indexOf(column) : -1;
    if (index < 0) { return { value: null, reason: subject + " column is missing" }; }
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

  var NARROWED_NOTE = "Uses an approved calculation on data your access permits; rows or columns may be restricted.";

  function isVerifiedStatus(status) { return status === "verified" || status === "verified_narrowed"; }

  function chipFor(verification) {
    var status = verification && verification.status;
    if (isVerifiedStatus(status) && verificationExpired(verification)) { return { key: "lapsed", text: "Lapsed" }; }
    if (status === "verified") { return { key: "verified", text: "Verified number" }; }
    if (status === "verified_narrowed") {
      var viewer = verification.data_mode === "viewer";
      return {
        key: "verified-narrowed",
        text: viewer ? "Verified calculation \u00b7 your data" : "Verified calculation \u00b7 shared data",
        note: viewer ? NARROWED_NOTE : "Uses an approved calculation on shared data; rows or columns may be restricted."
      };
    }
    if (status === "lapsed") { return { key: "lapsed", text: "Lapsed" }; }
    return { key: "unverified", text: "Not verified" };
  }

  function refreshAll() {
    registry.slice().forEach(function (el) { el.update(); });
  }

  function scheduleExpiry(verification) {
    var expires = verification && isVerifiedStatus(verification.status) && verification.expires_at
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

  function fingerprint(freshness) {
    var state = freshness || {};
    var queries = (state.queries || []).map(function (query) {
      var stable = {};
      Object.keys(query || {}).forEach(function (field) {
        if (!TICKING_FIELDS[field]) { stable[field] = query[field]; }
      });
      return stable;
    });
    return JSON.stringify([state.mode || null, state.held || null, !!state.numbers, !!state.disconnected, queries]);
  }

  function subscribe() {
    if (subscribed) { return; }
    subscribed = true;
    window.Agnes.components = window.AgnesComponents;
    var initial = true;
    window.Agnes.onData(function (freshness, reason, completed) {
      if (reason === "progress") {
        var done = Array.isArray(completed) ? completed : [];
        registry.slice().forEach(function (el) {
          if (typeof el.reads === "function" && el.reads(done)) { el.update(); }
        });
        return;
      }
      var next = fingerprint(freshness);
      var changed = next !== dataFingerprint;
      dataFingerprint = next;
      if (initial) { return; }
      if (!changed && reason === "sync") {
        registry.slice().forEach(function (el) {
          if (el._failed) { el.update(); }
        });
        return;
      }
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

  function errorCard(result) {
    var card = node("div", "agnes-card");
    card.appendChild(node("div", "agnes-note", result.reason));
    return card;
  }

  function pendingCard(selection, still) {
    var card = node("div", "agnes-card");
    var parts = Object.keys(selection.filters).sort().map(function (dim) {
      return dim + ": " + selection.filters[dim].join(", ");
    });
    var chosen = paramsOf(selection);
    Object.keys(chosen).sort().forEach(function (key) { parts.push(key + ": " + valueText(chosen[key])); });
    if (selection.range) { parts.push("period: " + rangeText(selection.range)); }
    var subject = parts.length ? " for " + parts.join("; ") : "";
    card.appendChild(node("div", "agnes-note", (still ? "Still running" : "Updating") + subject));
    if (still) {
      card.appendChild(node("div", "agnes-note", "Large selections can take a few minutes. The numbers appear here when they are ready."));
    }
    return card;
  }

  function decorate(el, results) {
    var card = el.firstChild;
    if (!card) { return; }
    var text = describeSelection(el._shownSelection, results[0].echo);
    if (text) { card.appendChild(node("div", "agnes-note", "Filtered by " + text)); }
    var literalTarget = el._shownKey && el.tagName === "AGNES-KPI" && attr(el, "target") !== "";
    if (literalTarget || results.some(function (result, i) { return i > 0 && result.unaffected; })) {
      card.appendChild(node("div", "agnes-note", "Target unaffected by filter"));
    }
  }

  function define(tag, queryNames, render, teardown) {
    function draw(el, results) {
      if (results[0].filtered && !results[0].ok) {
        if (teardown) { teardown(el); }
        replace(el, errorCard(results[0]));
        return;
      }
      render(el, results);
      decorate(el, results);
    }

    window.customElements.define(tag, class extends HTMLElement {
      connectedCallback() {
        installStyle();
        if (registry.indexOf(this) < 0) { registry.push(this); }
        syncReport(this);
        this.update();
        wakeParamFilters(this);
      }

      queries() {
        return queryNames(this).filter(Boolean);
      }

      disconnectedCallback() {
        var index = registry.indexOf(this);
        if (index >= 0) { registry.splice(index, 1); }
        if (teardown) { teardown(this); }
      }

      reads(names) {
        return queryNames(this).some(function (name) { return names.indexOf(name) >= 0; });
      }

      selection() {
        if (!this._selection) { this._selection = { filters: {}, range: null, params: {}, reportNames: {} }; }
        return this._selection;
      }

      applyParam(name, value, report) {
        var selection = this.selection();
        if (value === undefined) {
          delete selection.params[name];
          delete selection.reportNames[name];
        } else {
          selection.params[name] = JSON.parse(JSON.stringify(value));
          if (report) { selection.reportNames[name] = true; } else { delete selection.reportNames[name]; }
        }
        this.update();
      }

      applyFilter(dimension, values) {
        if (values && values.length) { this.selection().filters[dimension] = values.slice(); } else { delete this.selection().filters[dimension]; }
        this.update();
      }

      applyRange(range) {
        this.selection().range = range || null;
        this.update();
      }

      resetSelection() {
        this._selection = null;
        this.update();
      }

      update() {
        var self = this;
        var ticket = (this._ticket || 0) + 1;
        this._ticket = ticket;
        var dataset = attr(this, "data").slice(0, 64);
        if (dataset) {
          var staticResults = [datasetResult(dataset)];
          this._rendered = true;
          this._results = staticResults;
          this._waitingKey = null;
          this._shownKey = "";
          this._shownSelection = null;
          this.removeAttribute("aria-busy");
          draw(this, staticResults);
          return;
        }
        var boundQuery = attr(this, "query").slice(0, 64);
        if (boundQuery) { this.setAttribute("data-agnes-query", boundQuery); }
        var raw = this._selection
          ? {
            filters: JSON.parse(JSON.stringify(this._selection.filters)),
            range: this._selection.range,
            params: JSON.parse(JSON.stringify(this._selection.params || {})),
            reportNames: Object.assign({}, this._selection.reportNames)
          }
          : null;
        var names = queryNames(this);
        var requests = names.map(function (name) { return effective(name, raw); });
        var requested = requests.some(function (request) { return request === raw; }) ? raw : requests[0];
        var keys = requests.map(canonical);
        var key = keys.some(Boolean) ? JSON.stringify(keys) : "";
        if (key !== (this._shownKey || "") && key !== this._waitingKey) {
          this._waitingKey = key;
          this._results = null;
          this._rendered = true;
          if (teardown) { teardown(this); }
          replace(this, pendingCard(requested || { filters: {}, range: null }));
          this.setAttribute("aria-busy", "true");
          if (requested) {
            window.setTimeout(function () {
              if (self._waitingKey !== key || registry.indexOf(self) < 0) { return; }
              replace(self, pendingCard(requested, true));
            }, STILL_RUNNING_MS);
          }
        } else if (!this._rendered) {
          this.setAttribute("aria-busy", "true");
        }
        var settled = false;
        whenReady().then(function (available) {
          var names = queryNames(self);
          if (!available) { return names.map(function () { return normalise(null); }); }
          var pending = names.map(function (name, i) {
            return fetchQuery(name, raw).then(function (result) {
              if (i === 0 || !result.notApplicable) { return result; }
              return fetchQuery(name, null).then(function (plain) {
                return Object.assign({}, plain, { unaffected: true });
              });
            });
          });
          if (pending.length > 1) {
            pending[0].then(function (first) {
              if (settled || self._ticket !== ticket || registry.indexOf(self) < 0) { return; }
              self._waitingKey = null;
              self._shownKey = key;
              self._shownSelection = requested;
              draw(self, [first].concat(pending.slice(1).map(function () { return PENDING_RESULT; })));
            });
          }
          return Promise.all(pending);
        }).then(function (results) {
          settled = true;
          if (self._ticket !== ticket || registry.indexOf(self) < 0) { return; }
          var shown = queryNames(self);
          self._rendered = true;
          self._results = results;
          self._failed = results.some(function (result, i) { return !!shown[i] && !result.ok; });
          self._waitingKey = null;
          self._shownKey = key;
          self._shownSelection = requested;
          self.removeAttribute("aria-busy");
          draw(self, results);
        });
      }

      redraw() {
        if (this._results) { draw(this, this._results); }
      }
    });
  }

  function syncReport(el) {
    var names = Object.keys(reportParams);
    if (!el._selection && !reportRange && !names.length) { return; }
    var selection = el.selection();
    if (!selection.range || selection.range.report) { selection.range = reportRange; }
    Object.keys(selection.reportNames).forEach(function (key) {
      if (!Object.prototype.hasOwnProperty.call(reportParams, key)) {
        delete selection.params[key];
        delete selection.reportNames[key];
      }
    });
    names.forEach(function (key) {
      if (!Object.prototype.hasOwnProperty.call(selection.params, key) || selection.reportNames[key]) {
        selection.params[key] = JSON.parse(JSON.stringify(reportParams[key]));
        selection.reportNames[key] = true;
      }
    });
  }

  function readsOf(target) {
    return typeof target.queries === "function" ? target.queries() : [target.getAttribute("query")];
  }

  function targetSpecs(target, name) {
    return readsOf(target).map(function (query) { return declaredParam(entryInfo(query), name); }).filter(Boolean);
  }

  function aimedAt(el, target) {
    if (reportScope(el)) { return true; }
    return csv(attr(el, "for")).some(function (id) { return document.getElementById(id) === target; });
  }

  function wakeParamFilters(component) {
    paramFilters.slice().forEach(function (filter) {
      if (filter.isConnected && aimedAt(filter, component) && targetSpecs(component, attr(filter, "param")).length) {
        loadParam(filter);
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
    } else if (targetQuery && results[1] && results[1].pending) {
      hasTarget = false;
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
    chipBadge.title = chip.note || "Whether the number comes from an approved metric";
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
    var missing = [];
    var missingColumns = (verification && verification.missing_columns) || {};
    Object.keys(missingColumns).forEach(function (input) {
      missingColumns[input].forEach(function (column) { missing.push(input + "." + column); });
    });
    if (missing.length) { row("Input columns missing in every row", missing.join(", ")); }
    if (verification && isVerifiedStatus(verification.status)) {
      if (verification.metric_name) { row("Metric", verification.metric_name); }
      if (verification.approved_by_email) { row("Approved by", verification.approved_by_email); }
    }
    var wrap = node("div", "agnes-card");
    wrap.appendChild(list);
    var share = window.Agnes && window.Agnes.share;
    var numbersOn = !!(window.Agnes && typeof window.Agnes.freshness === "function" && window.Agnes.freshness().numbers);
    if (chip.note) { wrap.appendChild(node("div", "agnes-note", chip.note)); }
    if (share && numbersOn) {
      var link = node("a", null, "Check numbers");
      var resultId = result.resultId && /^[A-Za-z0-9_-]{1,64}$/.test(result.resultId) ? result.resultId : "";
      link.href = "/p/" + encodeURIComponent(share) + "/numbers" + (resultId ? "?result=" + encodeURIComponent(resultId) : "");
      if (window.parent === window) {
        link.target = "_top";
      } else if (inDock()) {
        link.target = "_top";
        link.addEventListener("click", function (event) {
          event.preventDefault();
          window.parent.postMessage({ type: "open-numbers", result: resultId || null }, "*");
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

  function targetsOf(el) {
    return csv(attr(el, "for")).map(function (id) { return document.getElementById(id); }).filter(function (target) {
      return target && typeof target.applyFilter === "function";
    });
  }

  function filterBox(el, labelText, control, onReset, note, extra) {
    var box = node("div", "agnes-filter-box");
    var label = node("label");
    label.appendChild(node("span", null, labelText));
    label.appendChild(control);
    box.appendChild(label);
    if (extra) { box.appendChild(extra); }
    var reset = node("button", null, "Reset");
    reset.type = "button";
    reset.addEventListener("click", onReset);
    box.appendChild(reset);
    if (note) { box.appendChild(node("span", "agnes-note", note)); }
    replace(el, box);
  }

  function optionValues(result, column) {
    var index = result.columns.indexOf(column);
    if (!result.ok || index < 0) { return { values: [], note: result.rowCap ? result.reason : "Options unavailable" }; }
    if (result.truncated || result.rows.length > OPTIONS_LIMIT) { return { values: [], note: "Too many options" }; }
    var values = [];
    result.rows.forEach(function (row) {
      var value = row[index];
      if (value !== null && value !== undefined && values.indexOf(value) < 0) { values.push(value); }
    });
    return { values: values, note: null };
  }

  function valueKey(value) {
    return JSON.stringify(value);
  }

  function setKey(value) {
    if (value === undefined) { return "undefined"; }
    return Array.isArray(value) ? JSON.stringify(value.map(valueKey).sort()) : valueKey(value);
  }

  function pyNumber(value) {
    var text = JSON.stringify(value);
    if (/^-?\d+$/.test(text) || !isFinite(value)) { return text; }
    var parts = Math.abs(value).toExponential().split("e");
    var digits = parts[0].replace(".", "");
    var exponent = Number(parts[1]);
    var sign = value < 0 ? "-" : "";
    if (exponent < -4 || exponent >= 16) {
      var mantissa = digits.length > 1 ? digits.charAt(0) + "." + digits.slice(1) : digits;
      var power = String(Math.abs(exponent));
      return sign + mantissa + "e" + (exponent < 0 ? "-" : "+") + (power.length < 2 ? "0" + power : power);
    }
    if (exponent < 0) { return sign + "0." + new Array(-exponent).join("0") + digits; }
    if (digits.length <= exponent + 1) { return sign + digits + new Array(exponent + 2 - digits.length).join("0") + ".0"; }
    return sign + digits.slice(0, exponent + 1) + "." + digits.slice(exponent + 1);
  }

  function pyJson(value) {
    if (typeof value === "number") { return pyNumber(value); }
    if (Array.isArray(value)) { return "[" + value.map(pyJson).join(",") + "]"; }
    if (value && typeof value === "object") {
      return "{" + Object.keys(value).sort().map(function (key) { return pyJson(key) + ":" + pyJson(value[key]); }).join(",") + "}";
    }
    if (typeof value === "string") {
      return JSON.stringify(value).replace(/[\u0080-\uffff]/g, function (ch) {
        return "\\u" + ("000" + ch.charCodeAt(0).toString(16)).slice(-4);
      });
    }
    return JSON.stringify(value);
  }

  function folded(text) {
    var value = String(text);
    if (typeof value.normalize === "function") { value = value.normalize("NFD"); }
    return value.replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }

  function matchesTerms(text, query) {
    var terms = folded(query).split(/\s+/).filter(Boolean);
    var haystack = folded(text);
    return terms.every(function (term) { return haystack.indexOf(term) >= 0; });
  }

  function convertOption(raw, type) {
    if (raw === null || raw === undefined) { return { skip: true }; }
    if (type === "string") {
      if (typeof raw === "string") { return { value: raw }; }
      return typeof raw === "number" && isFinite(raw) ? { value: String(raw) } : null;
    }
    if (type === "int") {
      var whole = typeof raw === "number" ? raw : typeof raw === "string" && /^-?\d+$/.test(raw.trim()) ? Number(raw) : NaN;
      return Number.isSafeInteger(whole) ? { value: whole } : null;
    }
    if (type === "float") {
      var number = typeof raw === "boolean" ? null : toNumber(raw);
      return number === null ? null : { value: number };
    }
    if (type === "bool") {
      if (typeof raw === "boolean") { return { value: raw }; }
      return raw === "true" || raw === "false" ? { value: raw === "true" } : null;
    }
    if (type === "date") {
      return typeof raw === "string" && ISO_DATE.test(raw) ? { value: raw } : null;
    }
    return null;
  }

  function convertOptions(raws, type) {
    var values = [];
    var seen = {};
    for (var i = 0; i < raws.length; i++) {
      var converted = convertOption(raws[i], type);
      if (!converted) { return null; }
      if (converted.skip) { continue; }
      var key = valueKey(converted.value);
      if (!seen[key]) {
        seen[key] = true;
        values.push(converted.value);
      }
    }
    return values;
  }

  function paramTargets(el) {
    var name = attr(el, "param");
    if (reportScope(el)) {
      return registry.filter(function (target) {
        return typeof target.applyParam === "function" && targetSpecs(target, name).length > 0;
      });
    }
    return csv(attr(el, "for")).map(function (id) { return document.getElementById(id); }).filter(function (target) {
      return target && typeof target.applyParam === "function";
    });
  }

  function paramShape(el) {
    var name = attr(el, "param");
    var specs = [];
    paramTargets(el).forEach(function (target) { specs = specs.concat(targetSpecs(target, name)); });
    if (!specs.length) {
      return { error: reportScope(el) ? "No number on this page takes " + name : "None of this filter's numbers take " + name };
    }
    var type = String(specs[0].type);
    if (specs.some(function (spec) { return String(spec.type) !== type; })) {
      return { error: "This filter's targets disagree on " + name };
    }
    var defaults = specs.map(function (spec) { return setKey(spec["default"]); });
    var allowed = specs.map(function (spec) { return Array.isArray(spec.allowed) ? setKey(spec.allowed) : ""; });
    var list = isListType(type);
    return {
      name: name,
      list: list,
      type: type.replace(/\[\]$/, ""),
      all: list && specs.every(function (spec) { return spec.all === true; }),
      known: specs[0]["default"] !== undefined && defaults.every(function (key) { return key === defaults[0]; }),
      def: specs[0]["default"],
      allowed: allowed[0] && allowed.every(function (key) { return key === allowed[0]; }) ? specs[0].allowed : null
    };
  }

  function typeWord(type) {
    return { string: "text", int: "whole-number", float: "number", bool: "true or false", date: "date" }[type] || type;
  }

  function paramSource(el, shape) {
    var optionsQuery = attr(el, "options-query");
    if (optionsQuery) {
      return fetchQuery(optionsQuery, null).then(function (result) {
        var index = result.columns.indexOf(attr(el, "options-column"));
        if (!result.ok || index < 0) { return { note: "Options unavailable" }; }
        if (result.truncated || result.rows.length > PARAM_OPTIONS_LIMIT) { return { note: "Too many options" }; }
        var found = convertOptions(result.rows.map(function (row) { return row[index]; }), shape.type);
        return found ? { values: found } : { note: "Options unavailable" };
      });
    }
    var raw = el.hasAttribute("options") ? csv(attr(el, "options")).filter(Boolean) : shape.allowed || [];
    var values = convertOptions(raw, shape.type);
    if (!values) { return Promise.resolve({ note: "Options must be " + typeWord(shape.type) + " values" }); }
    if (!values.length) { return Promise.resolve({ note: "Set options or options-query to list the choices" }); }
    return Promise.resolve({ values: values });
  }

  function sendProblem(el, name, value) {
    var members = Array.isArray(value) ? value : [value];
    if (members.length > MAX_LIST_ITEMS) {
      return "Pick at most " + MAX_LIST_ITEMS + " values (" + members.length + " picked)";
    }
    for (var i = 0; i < members.length; i++) {
      if (typeof members[i] === "string" && UNSENDABLE.test(members[i])) {
        return "\"" + members[i].slice(0, 40) + "\" contains a backslash or control character, which this report cannot use";
      }
    }
    var longest = 0;
    var report = reportScope(el);
    paramTargets(el).forEach(function (target) {
      var base = target._selection || { filters: {}, range: null, params: {}, reportNames: {} };
      var params = Object.assign({}, paramsOf(base));
      params[name] = value;
      var marks = Object.assign({}, base.reportNames || {});
      if (report) { marks[name] = true; } else { delete marks[name]; }
      var proposed = { filters: base.filters, range: base.range, params: params, reportNames: marks };
      readsOf(target).forEach(function (query) {
        var next = effective(query, proposed);
        if (next && selectionRefused(query, next)) { return; }
        var options = next ? runOptions(query, next) : {};
        if (options.params) { longest = Math.max(longest, pyJson(options.params).length); }
      });
    });
    return longest > MAX_PARAMS_BYTES ? "This selection is too long to send. Pick fewer or shorter values." : "";
  }

  function emitParam(el, name, value) {
    var report = reportScope(el);
    if (report) {
      var shape = el._param && el._param.shape;
      if (value === undefined) {
        delete reportParams[name];
        delete reportTypes[name];
      } else {
        reportParams[name] = value;
        reportTypes[name] = shape ? shape.type + (shape.list ? "[]" : "") : "";
      }
    }
    paramTargets(el).forEach(function (target) { target.applyParam(name, value, report); });
  }

  function problemBox(el, text) {
    if (el._param) { el._param.rendered = null; }
    var box = node("div", "agnes-filter-box");
    var label = node("label");
    label.appendChild(node("span", null, attr(el, "label") || attr(el, "param") || "Filter"));
    var select = node("select");
    select.disabled = true;
    select.title = text;
    label.appendChild(select);
    box.appendChild(label);
    box.appendChild(node("span", "agnes-note", text));
    replace(el, box);
  }

  function paramAuthorProblem(el) {
    var name = attr(el, "param");
    if (attr(el, "dimension")) { return "Use either param or dimension, not both"; }
    if (!name) { return "Name the query parameter in param"; }
    if (name === "from" || name === "to") { return "from and to are set by <agnes-time-filter>, not <agnes-filter>"; }
    return "";
  }

  function appliedValues(st) {
    var values = st.values.slice();
    var current = st.has ? st.applied : st.shape.known ? st.shape.def : undefined;
    var members = current === undefined ? [] : Array.isArray(current) ? current : [current];
    var keys = values.map(valueKey);
    members.forEach(function (member) {
      if (keys.indexOf(valueKey(member)) < 0) {
        keys.push(valueKey(member));
        values.push(member);
      }
    });
    return { values: values, current: current };
  }

  function searchField(st, onInput) {
    var search = node("input");
    search.type = "search";
    search.placeholder = "Search";
    search.value = st.search || "";
    search.setAttribute("aria-label", "Search options");
    search.addEventListener("input", function () {
      st.search = search.value;
      onInput();
    });
    return search;
  }

  function paramBox(el, content, onReset, extra) {
    var box = node("div", "agnes-filter-box");
    var group = node("span", "agnes-filter-stack");
    group.appendChild(node("span", "agnes-label", attr(el, "label") || attr(el, "param")));
    group.appendChild(content);
    box.appendChild(group);
    if (extra) { box.appendChild(extra); }
    var reset = node("button", null, "Reset");
    reset.type = "button";
    reset.addEventListener("click", onReset);
    box.appendChild(reset);
    replace(el, box);
  }

  function visibleIndexes(values, query, keep) {
    var matched = [];
    var total = 0;
    values.forEach(function (value, i) {
      if (!query || matchesTerms(String(value), query)) {
        total += 1;
        if (matched.length < SEARCH_SHOWN) { matched.push(i); }
      }
    });
    keep.forEach(function (i) {
      if (i < 0 || matched.indexOf(i) >= 0) { return; }
      if (matched.length >= SEARCH_SHOWN) { matched.pop(); }
      matched.push(i);
    });
    return { indexes: matched, total: total };
  }

  function shownNote(total) {
    return total > SEARCH_SHOWN ? "Showing " + SEARCH_SHOWN + " of " + total + ", type to narrow" : "";
  }

  function renderSingle(el, st) {
    var shape = st.shape;
    var name = shape.name;
    var known = appliedValues(st);
    var values = known.values;
    var current = known.current;
    var choice = "d";
    if (current !== undefined) {
      if (shape.list && Array.isArray(current) && !current.length && shape.all) {
        choice = "a";
      } else {
        var member = shape.list ? (Array.isArray(current) && current.length === 1 ? current[0] : undefined) : current;
        var at = member === undefined ? -1 : values.map(valueKey).indexOf(valueKey(member));
        if (at >= 0) { choice = "o" + at; }
      }
    }
    var withAll = shape.list && shape.all;
    var withDefault = !withAll || choice === "d";
    var select = node("select");
    select.setAttribute("aria-label", attr(el, "label") || name);
    var search = values.length > SEARCH_THRESHOLD ? searchField(st, function () { fill(); }) : null;
    var stack = node("span", "agnes-filter-stack");
    var shown = node("span", "agnes-note");
    var why = node("span", "agnes-note");
    function fill() {
      while (select.firstChild) { select.removeChild(select.firstChild); }
      if (withAll) {
        var all = node("option", null, "All");
        all.value = "a";
        select.appendChild(all);
      }
      if (withDefault) {
        var reset = node("option", null, "Default");
        reset.value = "d";
        select.appendChild(reset);
      }
      var keep = choice.charAt(0) === "o" ? [Number(choice.slice(1))] : [];
      var visible = visibleIndexes(values, search ? search.value : "", keep);
      visible.indexes.forEach(function (i) {
        var option = node("option", null, valueText(values[i]));
        option.value = "o" + i;
        select.appendChild(option);
      });
      select.value = choice;
      shown.textContent = shownNote(visible.total);
    }
    fill();
    select.addEventListener("change", function () {
      var picked = select.value;
      var value = picked === "a" ? [] : picked === "d" ? undefined : shape.list ? [values[Number(picked.slice(1))]] : values[Number(picked.slice(1))];
      var problem = value === undefined ? "" : sendProblem(el, name, value);
      if (problem) {
        select.value = choice;
        why.textContent = problem;
        return;
      }
      why.textContent = "";
      choice = picked;
      st.has = value !== undefined;
      st.applied = value;
      emitParam(el, name, value);
    });
    if (search) { stack.appendChild(search); }
    stack.appendChild(select);
    stack.appendChild(shown);
    paramBox(el, stack, function () {
      st.has = false;
      st.applied = undefined;
      emitParam(el, name, undefined);
      renderParam(el);
    }, why);
  }

  function renderMultiple(el, st) {
    var shape = st.shape;
    var name = shape.name;
    var known = appliedValues(st);
    var values = known.values;
    if (!st.draft) {
      st.draft = {};
      (Array.isArray(known.current) ? known.current : []).forEach(function (member) { st.draft[valueKey(member)] = true; });
    }
    var keys = values.map(valueKey);
    var stack = node("span", "agnes-filter-stack");
    var search = values.length > SEARCH_THRESHOLD ? searchField(st, function () { fill(); }) : null;
    var list = node("div", "agnes-filter-list");
    list.setAttribute("role", "group");
    list.setAttribute("aria-label", attr(el, "label") || name);
    var shown = node("span", "agnes-note");
    var count = node("span", "agnes-note");
    var apply = node("button", null, "Apply");
    apply.type = "button";
    var why = node("span", "agnes-note");
    function picked() {
      return values.filter(function (value, i) { return st.draft[keys[i]]; });
    }
    function check() {
      var chosen = picked();
      count.textContent = !st.has && !shape.known && !chosen.length ? "Report default" : chosen.length ? chosen.length + " selected" : shape.all ? "All" : "None selected";
      var problem = !chosen.length && !shape.all ? "Pick at least one value" : sendProblem(el, name, chosen);
      apply.disabled = !!problem;
      apply.title = problem;
      why.textContent = problem;
    }
    function fill() {
      while (list.firstChild) { list.removeChild(list.firstChild); }
      var visible = visibleIndexes(values, search ? search.value : "", []);
      visible.indexes.forEach(function (i) {
        var row = node("label", "agnes-filter-option");
        var box = node("input");
        box.type = "checkbox";
        box.checked = !!st.draft[keys[i]];
        box.addEventListener("change", function () {
          if (box.checked) { st.draft[keys[i]] = true; } else { delete st.draft[keys[i]]; }
          check();
        });
        row.appendChild(box);
        row.appendChild(node("span", null, valueText(values[i])));
        list.appendChild(row);
      });
      shown.textContent = values.length && !visible.total ? "No option matches" : shownNote(visible.total);
    }
    apply.addEventListener("click", function () {
      check();
      if (apply.disabled) { return; }
      st.has = true;
      st.applied = picked();
      emitParam(el, name, st.applied);
      check();
    });
    fill();
    check();
    if (search) { stack.appendChild(search); }
    stack.appendChild(list);
    stack.appendChild(shown);
    stack.appendChild(count);
    var actions = node("span", "agnes-filter-box");
    actions.appendChild(apply);
    actions.appendChild(why);
    paramBox(el, stack, function () {
      st.has = false;
      st.applied = undefined;
      st.draft = null;
      emitParam(el, name, undefined);
      renderParam(el);
    }, actions);
  }

  function renderParam(el) {
    var st = el._param;
    if (el.hasAttribute("multiple")) { renderMultiple(el, st); } else { renderSingle(el, st); }
  }

  function loadParam(el) {
    var st = el._param;
    st.ticket += 1;
    var ticket = st.ticket;
    var shape = paramShape(el);
    if (shape.error) {
      problemBox(el, shape.error);
      return;
    }
    if (el.hasAttribute("multiple") && !shape.list) {
      problemBox(el, "multiple needs a list parameter (string[] or int[]); " + shape.name + " takes one value");
      return;
    }
    paramSource(el, shape).then(function (found) {
      if (st.ticket !== ticket || !el.isConnected) { return; }
      if (found.note) {
        problemBox(el, found.note);
        return;
      }
      var rendered = JSON.stringify([shape, found.values]);
      if (st.rendered === rendered) { return; }
      st.shape = shape;
      st.values = found.values;
      renderParam(el);
      st.rendered = rendered;
    });
  }

  function connectParam(el) {
    var problem = paramAuthorProblem(el);
    if (problem) {
      problemBox(el, problem);
      return;
    }
    if (!el._param) { el._param = { has: false, applied: undefined, draft: null, values: [], shape: null, ticket: 0, search: "", rendered: null }; }
    problemBox(el, "Loading options");
    whenReady().then(function (available) {
      if (!available) {
        problemBox(el, "Options unavailable");
        return;
      }
      if (!el.isConnected) { return; }
      if (paramFilters.indexOf(el) < 0) { paramFilters.push(el); }
      if (!paramSubscribed) {
        paramSubscribed = true;
        var subscribing = true;
        window.Agnes.onData(function () {
          if (subscribing) { return; }
          paramFilters.slice().forEach(function (filter) { if (filter.isConnected) { loadParam(filter); } });
        });
        subscribing = false;
      }
      loadParam(el);
    });
  }

  window.customElements.define("agnes-filter", class extends HTMLElement {
    disconnectedCallback() {
      var index = paramFilters.indexOf(this);
      if (index >= 0) { paramFilters.splice(index, 1); }
    }

    connectedCallback() {
      installStyle();
      if (this.hasAttribute("param")) {
        connectParam(this);
        return;
      }
      var self = this;
      var optionsQuery = attr(this, "options-query");
      if (!optionsQuery) {
        this.build(csv(attr(this, "options")).filter(Boolean), null);
        return;
      }
      this.build([], "Loading options");
      whenReady().then(function (available) {
        return available ? fetchQuery(optionsQuery, null) : normalise(null);
      }).then(function (result) {
        if (!self.isConnected) { return; }
        var found = optionValues(result, attr(self, "options-column"));
        self.build(found.values, found.note);
      });
    }

    build(values, note) {
      var self = this;
      var dimension = attr(this, "dimension");
      var multiple = this.hasAttribute("multiple");
      var select = node("select");
      select.multiple = multiple;
      if (!multiple) {
        var all = node("option", null, "All");
        all.value = "";
        select.appendChild(all);
      }
      values.forEach(function (value, i) {
        var option = node("option", null, value);
        option.value = String(i);
        select.appendChild(option);
      });
      select.disabled = !dimension || !values.length;
      function emit() {
        var picked = [];
        Array.prototype.forEach.call(select.selectedOptions, function (option) {
          if (option.value !== "") { picked.push(values[Number(option.value)]); }
        });
        targetsOf(self).forEach(function (target) { target.applyFilter(dimension, picked); });
      }
      select.addEventListener("change", emit);
      filterBox(this, attr(this, "label") || dimension, select, function () {
        Array.prototype.forEach.call(select.options, function (option) { option.selected = !multiple && option.value === ""; });
        emit();
      }, dimension ? note : "Set param or dimension");
    }
  });

  function reportScope(el) {
    return attr(el, "scope") === "report" && !attr(el, "for");
  }

  function rangeTargets(el) {
    if (reportScope(el)) {
      return registry.filter(function (target) { return typeof target.applyRange === "function"; });
    }
    return targetsOf(el);
  }

  function anyTargetAllowsRange(el) {
    if (typeof window.Agnes.query !== "function") { return true; }
    var report = reportScope(el);
    return rangeTargets(el).some(function (target) {
      if (!report) { return allowsRange(entryInfo(target.getAttribute("query"))); }
      return readsOf(target).some(function (query) { return takesRange(entryInfo(query)); });
    });
  }

  function rangeBounds(el) {
    var bounds = { min: "", max: "", from: "", to: "" };
    var ranges = [];
    var report = reportScope(el);
    rangeTargets(el).forEach(function (target) {
      var queries = report ? readsOf(target) : [target.getAttribute("query")];
      queries.forEach(function (query) { ranges.push(rangeOf(entryInfo(query))); });
    });
    ranges.forEach(function (range) {
      if (!range) { return; }
      if (range.from.min && range.from.min > bounds.min) { bounds.min = range.from.min; }
      if (range.to.max && (!bounds.max || range.to.max < bounds.max)) { bounds.max = range.to.max; }
      if (!bounds.from) { bounds.from = range.from["default"] || ""; }
      if (!bounds.to) { bounds.to = range.to["default"] || ""; }
    });
    return bounds;
  }

  function dateInput(labelText) {
    var label = node("label");
    label.appendChild(node("span", null, labelText));
    var input = node("input");
    input.type = "date";
    label.appendChild(input);
    return { label: label, input: input };
  }

  window.customElements.define("agnes-time-filter", class extends HTMLElement {
    connectedCallback() {
      installStyle();
      var self = this;
      var customOption = node("option", null, "Custom range");
      customOption.value = "custom";
      var visibility = function () {
        self.hidden = !anyTargetAllowsRange(self);
      };
      whenReady().then(visibility);
      document.addEventListener("agnes:data", visibility);
      var days = csv(attr(this, "presets") || "7,30,90").map(Number).filter(function (n) {
        return n > 0 && n <= 3650 && Math.floor(n) === n;
      });
      var select = node("select");
      var all = node("option", null, "Report period");
      all.value = "";
      select.appendChild(all);
      days.forEach(function (n) {
        var option = node("option", null, "Last " + n + " days");
        option.value = String(n);
        select.appendChild(option);
      });
      select.appendChild(customOption);
      var from = dateInput("From");
      var to = dateInput("To (inclusive)");
      var apply = node("button", null, "Apply range");
      apply.type = "button";
      var custom = node("span", "agnes-range-custom");
      custom.appendChild(from.label);
      custom.appendChild(to.label);
      custom.appendChild(apply);
      custom.hidden = true;
      function valid() {
        var start = from.input.value;
        var end = to.input.value;
        if (!ISO_DATE.test(start) || !ISO_DATE.test(end) || start > end) { return false; }
        if (from.input.min && start < from.input.min) { return false; }
        return !(to.input.max && end > to.input.max);
      }
      function sync() { apply.disabled = !valid(); }
      function showCustom() {
        var bounds = rangeBounds(self);
        [from.input, to.input].forEach(function (input) {
          input.min = bounds.min;
          input.max = bounds.max;
        });
        if (!from.input.value) { from.input.value = bounds.from; }
        if (!to.input.value) { to.input.value = bounds.to; }
        custom.hidden = false;
        sync();
      }
      function emit(range) {
        var report = reportScope(self);
        if (range && report) { range.report = true; }
        if (report) { reportRange = range; }
        rangeTargets(self).forEach(function (target) { target.applyRange(range); });
      }
      select.addEventListener("change", function () {
        if (select.value === "custom") {
          showCustom();
          return;
        }
        custom.hidden = true;
        emit(select.value ? { last_days: Number(select.value) } : null);
      });
      from.input.addEventListener("input", sync);
      to.input.addEventListener("input", sync);
      apply.addEventListener("click", function () {
        if (valid()) { emit({ from: from.input.value, to: to.input.value }); }
      });
      filterBox(this, attr(this, "label") || "Period", select, function () {
        select.value = "";
        custom.hidden = true;
        emit(null);
      }, null, custom);
    }
  });

  var ACTION_ID = /^[a-z][a-z0-9_-]{0,39}$/;
  var ALIAS = /^[A-Za-z_][A-Za-z0-9_]{0,31}$/;
  var RESULT_ID = /^[A-Za-z0-9_-]{1,64}$/;

  function actionHref(el) {
    var path = window.location.pathname.match(/^\/p\/([^/]+)(?:\/v\/(\d{1,9}))?(?:\/|$)/);
    var share = (window.Agnes && window.Agnes.share) || (path ? decodeURIComponent(path[1]) : "");
    var id = attr(el, "action");
    if (!share || !ACTION_ID.test(id)) { return ""; }
    var href = "/p/" + encodeURIComponent(share) + "/actions/" + id;
    var pairs = [];
    if (path && path[2]) { pairs.push("v=" + path[2]); }
    csv(attr(el, "results")).forEach(function (part) {
      var cut = part.indexOf("=");
      var alias = cut > 0 ? part.slice(0, cut).trim() : "";
      var resultId = cut > 0 ? part.slice(cut + 1).trim() : "";
      if (ALIAS.test(alias) && RESULT_ID.test(resultId) && pairs.length < 16) {
        pairs.push("r." + alias + "=" + encodeURIComponent(resultId));
      }
    });
    return pairs.length ? href + "?" + pairs.join("&") : href;
  }

  window.customElements.define("agnes-action", class extends HTMLElement {
    connectedCallback() {
      installStyle();
      var self = this;
      function draw() {
        var href = actionHref(self);
        if (!href) { return false; }
        var link = node("a", "agnes-action-link", attr(self, "label") || "Open action");
        link.href = href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        replace(self, link);
        self.hidden = false;
        return true;
      }
      if (draw()) { return; }
      self.hidden = true;
      function retry() { draw(); }
      document.addEventListener("agnes:data", retry, { once: true });
      document.addEventListener("DOMContentLoaded", retry, { once: true });
      window.addEventListener("load", retry, { once: true });
    }
  });

  window.AgnesComponents = { version: CONTRACT_VERSION };

  define("agnes-kpi", function (el) { return [attr(el, "query"), attr(el, "target-query")]; }, renderKpi);
  define("agnes-table", queryOf, renderTable);
  define("agnes-chart", queryOf, renderChart, destroyChart);
  define("agnes-provenance", queryOf, renderProvenance);
})();
