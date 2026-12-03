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
  var PARAM_FORMATS = {
    year_month: { pattern: /^[0-9]{4}-(0[1-9]|1[0-2])$/, usage: "a year and month YYYY-MM with the month 01 to 12, such as 2026-01" }
  };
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
  var SIGN_IN = "Sign in to filter these numbers";
  var DRILL_DELAY_MS = 250;
  var held = [];
  var flushTimer = null;
  var validity = new Map();
  var themeWatched = false;
  var focusWatched = false;
  var focusMoves = 0;
  var explicitChoices = new Map();
  var disconnectWatched = false;
  var lockables = [];

  var registry = [];
  var waiting = [];
  var inflight = new Map();
  var runScopes = 0;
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
    ".agnes-action-link{display:inline-block;padding:.45rem .9rem;border:1px solid var(--agnes-border,var(--ds-border,#d0d5dd));border-radius:var(--agnes-radius,var(--ds-radius,8px));font:inherit;font-weight:600;text-decoration:none;color:var(--agnes-text,var(--ds-text,inherit))}",
    ".agnes-drill-bar{display:flex;flex-wrap:wrap;align-items:center;gap:.4rem .6rem;margin-bottom:.4rem;font-size:.85em}",
    ".agnes-drill-bar [hidden]{display:none}",
    ".agnes-drill-choices{flex-basis:100%}",
    ".agnes-drill-choices .agnes-filter-list{flex-direction:row;flex-wrap:wrap;gap:.3rem;max-height:12rem}",
    ".agnes-drill-pick{font:inherit;color:inherit;background:none;border:0;padding:0;text-align:inherit;cursor:pointer;text-decoration:underline dotted;text-underline-offset:.2em}",
    ".agnes-drill-choices .agnes-drill-pick{border:1px solid var(--agnes-border,var(--ds-border,currentColor));border-radius:999px;padding:.15rem .6rem;text-decoration:none}",
    ".agnes-drill-pick[aria-pressed=true]{font-weight:600;outline:2px solid var(--agnes-selected-line,var(--ds-state-selected-line,currentColor));outline-offset:1px}",
    ".agnes-drill-pick:disabled{cursor:default;text-decoration:none;opacity:var(--agnes-disabled-opacity,var(--ds-disabled-opacity,.5))}",
    "agnes-table tr.agnes-drill-row{cursor:pointer}",
    "agnes-table tr.agnes-drill-row:hover td,agnes-table tr.agnes-drill-row:focus-within td{background:var(--agnes-hover,var(--ds-state-hover,transparent))}",
    "agnes-table tr.agnes-drill-row.agnes-drill-picked td{background:var(--agnes-selected,var(--ds-state-selected-bg,color-mix(in srgb,currentColor 12%,transparent)))}",
    "agnes-table tr.agnes-drill-picked td:first-child{box-shadow:inset 3px 0 0 var(--agnes-selected-line,var(--ds-state-selected-line,currentColor))}",
    "@media (pointer:coarse){.agnes-drill-choices .agnes-drill-pick,.agnes-drill-choices>button,.agnes-drill-bar>button{min-height:44px;min-width:44px}agnes-table tr.agnes-drill-row td{height:44px}}"
  ].join("\n");

  function installStyle() {
    watchDisconnect();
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
    return window.Agnes && typeof window.Agnes.query === "function" ? window.Agnes.query(name) : null;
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
      rowCap: code === ROW_CAP, code: code, status: (error && error.status) || null
    };
  }

  var BINDING_MARK = "agnes-binding";
  var REFUSED_CODES = {
    audience_exceeded: true, code_review_pending: true, principal_not_supported: true, disconnected: true,
    sign_in_required: true, password_required: true, invalid_data_token: true, version_not_current: true,
    filter_not_allowed: true
  };

  function bindingOutcome(name, result) {
    if (result && result.ok) { return { name: name, state: "ready", reason: null, rows: result.rows.length }; }
    var code = (result && result.code) || null;
    var status = result && result.status;
    var state = code === "run_timeout" ? "timed_out" : (REFUSED_CODES[code] || status === 401 || status === 403) ? "refused" : "failed";
    return { name: name, state: state, reason: code ? String(code).slice(0, 64) : "data_unavailable", rows: null };
  }

  function unavailable(error) {
    var result = normalise(null);
    result.code = (error && error.code) || null;
    result.status = (error && error.status) || null;
    return result;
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
        reason: withheld.charAt(0).toUpperCase() + withheld.slice(1), code: body.last_error
      };
    }
    return {
      echo: body.filters_echo || null,
      unchecked: body.checked === false,
      resultId: body.filters_echo ? body.result_id || null : null,
      traceId: typeof body.result_id === "string" ? body.result_id : null,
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
    return { ok: true, columns: columns, rows: rows, truncated: false, verification: null, refreshedAt: null, reason: null, dataset: name };
  }

  function markBinding(el, query, result, extra) {
    if (!query) { return; }
    el.setAttribute(result.dataset ? "data-agnes-dataset" : "data-agnes-query", query.slice(0, 64));
    el.setAttribute("data-agnes-source", result.dataset ? "static" : "component");
    if (!result.dataset && typeof result.traceId === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(result.traceId)) {
      el.setAttribute("data-agnes-result", result.traceId);
    }
    Object.keys(extra).forEach(function (name) {
      if (extra[name]) { el.setAttribute(name, extra[name]); }
    });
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

  function requestQuery(name, selection, canon, unbound, scope) {
    return new Promise(function (resolve) {
      try {
        if (canon && typeof window.Agnes.run !== "function") {
          resolve(failure(null, true));
          return;
        }
        var mark = unbound ? undefined : BINDING_MARK;
        var options = canon ? runOptions(name, selection) : null;
        if (options && scope) { options.scope = scope; }
        var request = canon ? window.Agnes.run(name, options, mark) : window.Agnes.data(name, mark, scope || undefined);
        request.then(
          function (body) { resolve(normalise(body)); },
          function (error) { resolve(canon || capped(error) ? failure(error, !!canon, null, selection) : unavailable(error)); }
        );
      } catch (err) {
        resolve(canon ? failure(err, true, null, selection) : unavailable(err));
      }
    });
  }

  function runsDirect(name) {
    return typeof window.Agnes.runsDirect === "function" && window.Agnes.runsDirect(name) === true;
  }

  function runScope(el) {
    if (!el._runScope) {
      runScopes += 1;
      el._runScope = "w" + runScopes;
    }
    return el._runScope;
  }

  function fetchQuery(name, selection, unbound, scope) {
    if (!name) { return Promise.resolve(normalise(null)); }
    selection = effective(name, selection);
    var canon = canonical(selection);
    var refusal = canon ? selectionRefused(name, selection) : "";
    if (refusal) {
      var refused = failure({ code: "filter_not_allowed" }, true, refusal);
      return Promise.resolve(refused);
    }
    if (scope && runsDirect(name)) { return requestQuery(name, selection, canon, unbound, scope); }
    var key = canon ? name + "\u0000" + canon : name;
    if (!inflight.has(key)) {
      var pending = requestQuery(name, selection, canon, unbound, null);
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
    var card = bodyOf(el).firstChild;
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
        if (el._shell) {
          el._marks = [];
          paintDrill(el);
        }
        return;
      }
      render(el, results);
      decorate(el, results);
      if (el._shell) {
        validity = new Map();
        paintDrill(el);
      }
    }

    window.customElements.define(tag, class extends HTMLElement {
      connectedCallback() {
        installStyle();
        validity = new Map();
        if (isDrill(this)) { drillShell(this); }
        if (registry.indexOf(this) < 0) { registry.push(this); }
        syncReport(this);
        syncExplicit(this);
        this.update();
        wakeParamFilters(this);
      }

      queries() {
        return queryNames(this).filter(Boolean);
      }

      disconnectedCallback() {
        var index = registry.indexOf(this);
        if (index >= 0) { registry.splice(index, 1); }
        validity = new Map();
        if (this._drill) { this._drill.adopted = false; }
        this._lostFocus = null;
        if (teardown) { teardown(this); }
      }

      reads(names) {
        return queryNames(this).some(function (name) { return names.indexOf(name) >= 0; });
      }

      selection() {
        if (!this._selection) { this._selection = { filters: {}, range: null, params: {}, reportNames: {} }; }
        return this._selection;
      }

      setParam(name, value, report) {
        var selection = this.selection();
        if (value === undefined || drives(this, name)) {
          delete selection.params[name];
          delete selection.reportNames[name];
        } else {
          selection.params[name] = JSON.parse(JSON.stringify(value));
          if (report) { selection.reportNames[name] = true; } else { delete selection.reportNames[name]; }
        }
      }

      applyParam(name, value, report) {
        this.setParam(name, value, report);
        this.update();
      }

      hold() {
        this._ticket = (this._ticket || 0) + 1;
        if (!attr(this, "data")) { this.stage(); }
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

      stage() {
        var self = this;
        var boundQuery = attr(this, "query").slice(0, 64);
        if (boundQuery) { this.setAttribute("data-agnes-query", boundQuery); }
        var raw = null;
        if (this._selection) {
          var params = {};
          var marks = {};
          Object.keys(this._selection.params || {}).forEach(function (name) {
            if (drives(self, name)) { return; }
            params[name] = JSON.parse(JSON.stringify(self._selection.params[name]));
            if (self._selection.reportNames[name]) { marks[name] = true; }
          });
          raw = { filters: JSON.parse(JSON.stringify(this._selection.filters)), range: this._selection.range, params: params, reportNames: marks };
        }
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
          if (this._shell) {
            this._marks = [];
            paintDrill(this);
          }
          if (requested) {
            window.setTimeout(function () {
              if (self._waitingKey !== key || registry.indexOf(self) < 0) { return; }
              replace(self, pendingCard(requested, true));
            }, STILL_RUNNING_MS);
          }
        } else if (!this._rendered) {
          this.setAttribute("aria-busy", "true");
        }
        return { raw: raw, key: key, requested: requested };
      }

      update() {
        var self = this;
        if (flushTimer && held.indexOf(this) >= 0) {
          this.hold();
          return;
        }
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
          this._outcomes = [];
          this._paintedTicket = ticket;
          return;
        }
        var staged = this.stage();
        var raw = staged.raw;
        var key = staged.key;
        var requested = staged.requested;
        var settled = false;
        whenReady().then(function (available) {
          var names = queryNames(self);
          if (!available) { return names.map(function () { return normalise(null); }); }
          var pending = names.map(function (name, i) {
            return fetchQuery(name, raw, false, runScope(self)).then(function (result) {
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
          self._outcomes = shown.map(function (name, i) { return name ? bindingOutcome(name, results[i]) : null; }).filter(Boolean);
          self._paintedTicket = ticket;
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
      if (drives(el, key)) {
        delete selection.params[key];
        delete selection.reportNames[key];
        return;
      }
      if (!Object.prototype.hasOwnProperty.call(selection.params, key) || selection.reportNames[key]) {
        selection.params[key] = JSON.parse(JSON.stringify(reportParams[key]));
        selection.reportNames[key] = true;
      }
    });
  }

  function syncExplicit(el) {
    var id = el.id || attr(el, "id");
    if (!id) { return; }
    explicitChoices.forEach(function (choice, key) {
      if (key.split("\u0000")[0] !== id) { return; }
      var name = key.slice(id.length + 1);
      var drilled = declaredDrivers(name).some(function (driver) { return !isFilterDriver(driver); });
      if (!drilled) { return; }
      var marked = el._selection && el._selection.reportNames[name];
      if (!choice.has && (marked || !el._selection)) { return; }
      el.setParam(name, choice.has ? choice.value : undefined, false);
    });
  }

  function recordExplicit(step) {
    var cleared = step.report || step.value === undefined;
    if (step.report) {
      Array.from(explicitChoices.keys()).forEach(function (key) {
        if (key.slice(key.indexOf("\u0000") + 1) === step.name) { explicitChoices.set(key, { has: false, value: undefined }); }
      });
    }
    var ids = [];
    step.targets.forEach(function (target) {
      var id = target.id || attr(target, "id");
      if (id && ids.indexOf(id) < 0) { ids.push(id); }
    });
    step.drivers.forEach(function (driver) {
      csv(attr(driver, isFilterDriver(driver) ? "for" : "drill-for")).filter(Boolean).forEach(function (id) {
        if (ids.indexOf(id) < 0) { ids.push(id); }
      });
    });
    ids.forEach(function (id) {
      var value = cleared ? undefined : JSON.parse(JSON.stringify(step.value));
      explicitChoices.set(id + "\u0000" + step.name, { has: !cleared, value: value });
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
    validity = new Map();
    paramFilters.slice().forEach(function (filter) {
      if (filter.isConnected && aimedAt(filter, component) && targetSpecs(component, attr(filter, "param")).length) {
        loadParam(filter);
      }
    });
    registry.forEach(function (source) {
      if (source._shell && source !== component) { paintDrill(source); }
    });
  }

  function bodyOf(el) {
    return el._shell ? el._shell.body : el;
  }

  function sourceOf(el) {
    return attr(el, "query") + "\u0000" + attr(el, "data") + "\u0000" + attr(el, "drill");
  }

  function watchFocus() {
    if (focusWatched) { return; }
    focusWatched = true;
    document.addEventListener("focusin", function () { focusMoves += 1; }, true);
  }

  function replace(el, child) {
    var host = bodyOf(el);
    var was = el._shell ? activeIn(host) : null;
    while (host.firstChild) { host.removeChild(host.firstChild); }
    host.appendChild(child);
    if (was) {
      el._lostFocus = null;
      var match = was._drillKey === undefined ? null : walkFind(child, function (item) { return item._drillKey === was._drillKey; });
      if (match) {
        refocus(child, was._drillKey, null);
        return;
      }
      var fallback = shellFocus(el);
      refocus(child, undefined, fallback);
      if (was._drillKey !== undefined) {
        el._lostFocus = { key: was._drillKey, fallback: fallback, moves: focusMoves, source: sourceOf(el) };
      }
      return;
    }
    var lost = el._lostFocus;
    if (!lost) { return; }
    if (document.activeElement !== lost.fallback || focusMoves !== lost.moves || sourceOf(el) !== lost.source) {
      el._lostFocus = null;
      return;
    }
    var back = walkFind(child, function (item) { return item._drillKey === lost.key; });
    if (back) {
      el._lostFocus = null;
      refocus(child, lost.key, null);
    }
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
    var valueNode = node("div", "agnes-value", measured.value === null ? "—" : displayValue(measured.value, format, unit));
    if (measured.value !== null && attr(el, "value").length <= 200) {
      markBinding(valueNode, valueResult.dataset || attr(el, "query"), valueResult, {
        "data-agnes-column": attr(el, "value"),
        "data-agnes-format": format === "percent" || format === "currency" ? format : "number"
      });
    }
    card.appendChild(valueNode);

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
    if (!valueResult.unchecked) {
      var chip = chipFor(valueResult.verification);
      var chipBadge = node("span", "agnes-badge agnes-chip-" + chip.key, chip.text);
      chipBadge.title = chip.note || "Whether the number comes from an approved metric";
      badges.appendChild(chipBadge);
    }
    card.appendChild(badges);
    replace(el, card);
    scheduleExpiry(valueResult.verification);
  }

  function traceCell(cell, column, numeric) {
    cell.setAttribute("data-agnes-column", column);
    cell.setAttribute("data-agnes-format", numeric ? "number" : "text");
  }

  function renderTable(el, results) {
    var result = results[0];
    var wrap = node("div", "agnes-card");
    if (el._shell) {
      el._marks = [];
      el._drillMissing = "";
    }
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
    var keyName = keyIndex >= 0 && attr(el, "key").length <= 200 ? attr(el, "key") : "";
    markBinding(table, result.dataset || attr(el, "query"), result, { "data-agnes-key-field": keyName });
    var head = node("tr");
    columns.forEach(function (column, i) {
      head.appendChild(node("th", numeric[i] ? "agnes-num" : "", labels[i] || column));
    });
    var thead = node("thead");
    thead.appendChild(head);
    table.appendChild(thead);
    var body = node("tbody");
    var cfg = el._shell ? drillConfig(el) : null;
    var drillColumn = el._shell ? attr(el, "drill-column") || attr(el, "key") || columns[0] : "";
    var drillIndex = drillColumn ? result.columns.indexOf(drillColumn) : -1;
    if (el._shell && drillIndex < 0) { el._drillMissing = drillColumn; }
    var buttonAt = Math.max(columns.indexOf(drillColumn), 0);
    var marks = [];
    shown.forEach(function (row, position) {
      var tr = node("tr");
      if (keyIndex < 0) { tr.setAttribute("data-agnes-row", String(position)); }
      var hasKey = keyIndex >= 0 && row[keyIndex] !== null && row[keyIndex] !== undefined;
      var rowKey = hasKey ? String(row[keyIndex]) : "";
      if (hasKey && rowKey.length <= 200) {
        tr.setAttribute("data-agnes-key", rowKey);
        if (typeof row[keyIndex] === "number" || typeof row[keyIndex] === "boolean") { tr.setAttribute("data-agnes-key-type", typeof row[keyIndex]); }
      }
      var mark = cfg && cfg.ok && drillIndex >= 0 ? markFor(cfg, row[drillIndex]) : null;
      indexes.forEach(function (index, i) {
        var raw = index >= 0 ? row[index] : null;
        var text = raw === null || raw === undefined ? "" : numeric[i] ? formatNumber(toNumber(raw), "number", "") : String(raw);
        var traced = index >= 0 && columns[i].length <= 200 && rowKey.length <= 200;
        if (!mark || i !== buttonAt) {
          var plain = node("td", numeric[i] ? "agnes-num" : "", text);
          if (traced) { traceCell(plain, columns[i], numeric[i]); }
          tr.appendChild(plain);
          return;
        }
        var cell = node("td", numeric[i] ? "agnes-num" : "");
        if (traced) { traceCell(cell, columns[i], numeric[i]); }
        var button = node("button", "agnes-drill-pick", text === "" ? "(empty)" : text);
        button.type = "button";
        button._drillKey = mark.key;
        mark.label = button.textContent;
        button.addEventListener("click", function (event) { drillPick(el, mark, event); });
        cell.appendChild(button);
        tr.appendChild(cell);
        mark.button = button;
      });
      if (mark) {
        mark.ok = true;
        mark.tr = tr;
        tr.addEventListener("click", function (event) {
          if (!rowClickIgnored(event, tr)) { drillPick(el, mark, event); }
        });
        marks.push(mark);
      }
      body.appendChild(tr);
    });
    table.appendChild(body);
    wrap.appendChild(table);
    if (result.rows.length > TABLE_ROW_LIMIT) {
      wrap.appendChild(node("div", "agnes-note", "Showing the first " + TABLE_ROW_LIMIT + " of " + result.rows.length + " rows"));
    }
    if (el._shell) { el._marks = marks; }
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
    if (el._shell) {
      el._marks = [];
      el._drillMissing = "";
    }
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
    var options = { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: seriesNames.length > 1 } } };
    if (el._shell) {
      var marks = chartMarks(el, result, labels, xi);
      el._marks = marks;
      options.onHover = function (event, elements) {
        var hit = elements && elements[0];
        canvas.style.cursor = hit && marks[hit.index] && marks[hit.index].ok ? "pointer" : "";
      };
      canvas.addEventListener("click", function (event) {
        var chart = el._chart;
        if (event.defaultPrevented || !chart || typeof chart.getElementsAtEventForMode !== "function") { return; }
        var hits = chart.getElementsAtEventForMode(event, "index", { intersect: true }, false);
        if (hits.length) { drillPick(el, marks[hits[0].index], event); }
      });
    }
    el._chart = new window.Chart(canvas, {
      type: type,
      data: { labels: labels, datasets: datasets },
      options: options
    });
  }

  function chartMarks(el, result, labels, xi) {
    var cfg = drillConfig(el);
    var drillColumn = attr(el, "drill-column") || attr(el, "x");
    var di = result.columns.indexOf(drillColumn);
    if (di < 0) { el._drillMissing = drillColumn; }
    var marks = labels.map(function (label) { return { label: label, key: null, value: undefined, ok: false, why: "" }; });
    if (!cfg.ok || di < 0) { return marks; }
    var broken = [];
    result.rows.forEach(function (row) {
      var at = labels.indexOf(String(row[xi]));
      var mark = marks[at];
      var found = markFor(cfg, row[di]);
      if (!found) {
        mark.why = mark.why || "This value cannot be used as a filter";
        broken[at] = true;
      } else if (mark.key !== null && mark.key !== found.key) {
        mark.why = "Rows with different values share this label";
        broken[at] = true;
      } else {
        mark.key = found.key;
        mark.value = found.value;
      }
    });
    marks.forEach(function (mark, i) { mark.ok = !broken[i] && mark.key !== null; });
    return marks;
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
    if (!result.unchecked) {
      row("Status", chip.text + (verification && verification.reason ? " (" + String(verification.reason).replace(/_/g, " ") + ")" : ""));
    }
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

  function lockFilter(el) {
    markOff(el, false);
    var box = el.firstChild;
    if (!box || box._locked) { return; }
    box._locked = true;
    (function disable(item) {
      var kids = item.children || [];
      for (var i = 0; i < kids.length; i++) {
        if (kids[i].tagName === "SELECT" || kids[i].tagName === "INPUT" || kids[i].tagName === "BUTTON") { kids[i].disabled = true; }
        disable(kids[i]);
      }
    })(box);
    box.appendChild(node("span", "agnes-note", filterNote()));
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

  function isFilterDriver(el) {
    return el.tagName === "AGNES-FILTER";
  }

  function driverParam(el) {
    return attr(el, isFilterDriver(el) ? "param" : "drill");
  }

  function driverReport(el) {
    return isFilterDriver(el) ? reportScope(el) : !attr(el, "drill-for");
  }

  function paramTargets(el, declared) {
    var name = driverParam(el);
    var found;
    if (driverReport(el)) {
      found = registry.filter(function (target) {
        return typeof target.applyParam === "function" && targetSpecs(target, name).length > 0;
      });
    } else {
      found = csv(attr(el, isFilterDriver(el) ? "for" : "drill-for")).map(function (id) { return document.getElementById(id); }).filter(function (target) {
        return target && typeof target.applyParam === "function";
      });
    }
    var excluded = declared ? declares : drives;
    return found.filter(function (target, i) { return !excluded(target, name) && found.indexOf(target) === i; });
  }

  function specsOf(targets, name) {
    var specs = [];
    targets.forEach(function (target) { specs = specs.concat(targetSpecs(target, name)); });
    return specs;
  }

  function manifestLoaded() {
    if (!window.Agnes) { return false; }
    if (typeof window.Agnes.freshness !== "function") { return true; }
    var state;
    try { state = window.Agnes.freshness() || {}; } catch (err) { return true; }
    if (state.disconnected) { return true; }
    return (!!state.mode && state.mode !== "none") || (Array.isArray(state.queries) && state.queries.length > 0);
  }

  function paramShape(el, targets) {
    var name = driverParam(el);
    var filter = isFilterDriver(el);
    var specs = specsOf(targets || paramTargets(el), name);
    if (!specs.length) {
      if (!manifestLoaded()) { return { loading: true }; }
      if (driverReport(el)) { return { error: "No number on this page takes " + name }; }
      return { error: filter ? "None of this filter's numbers take " + name : "None of the numbers in drill-for take " + name };
    }
    var type = String(specs[0].type);
    if (specs.some(function (spec) { return String(spec.type) !== type; })) {
      return { error: filter ? "This filter's targets disagree on " + name : "The numbers this " + nounOf(el) + " filters disagree on " + name };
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
      return fetchQuery(optionsQuery, null, true).then(function (result) {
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

  function valueProblem(value) {
    if (value === undefined) { return ""; }
    var members = Array.isArray(value) ? value : [value];
    if (members.length > MAX_LIST_ITEMS) {
      return "Pick at most " + MAX_LIST_ITEMS + " values (" + members.length + " picked)";
    }
    for (var i = 0; i < members.length; i++) {
      if (typeof members[i] === "string" && UNSENDABLE.test(members[i])) {
        return "\"" + members[i].slice(0, 40) + "\" contains a backslash or control character, which this report cannot use";
      }
    }
    return "";
  }

  function planProblem(steps) {
    for (var s = 0; s < steps.length; s++) {
      var problem = valueProblem(steps[s].value) || declarationProblem(steps[s]);
      if (problem) { return problem; }
    }
    var affected = [];
    steps.forEach(function (step) {
      step.targets.forEach(function (target) { if (affected.indexOf(target) < 0) { affected.push(target); } });
    });
    var longest = 0;
    affected.forEach(function (target) {
      var base = target._selection || { filters: {}, range: null, params: {}, reportNames: {} };
      var params = {};
      var marks = {};
      Object.keys(paramsOf(base)).forEach(function (key) {
        if (drives(target, key)) { return; }
        params[key] = base.params[key];
        if (base.reportNames && base.reportNames[key]) { marks[key] = true; }
      });
      steps.forEach(function (step) {
        if (step.targets.indexOf(target) < 0) { return; }
        if (step.value === undefined) {
          delete params[step.name];
          delete marks[step.name];
          return;
        }
        params[step.name] = step.value;
        if (step.report) { marks[step.name] = true; } else { delete marks[step.name]; }
      });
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

  function declarationProblem(step) {
    if (step.value === undefined) { return ""; }
    var specs = specsOf(step.targets, step.name);
    for (var f = 0; f < specs.length; f++) {
      var formatText = formatProblem(specs[f], step.value);
      if (formatText) { return formatText; }
    }
    var misfit = specs.some(function (spec) { return !fitsSpec(spec, step.value); });
    return misfit ? "That choice is outside what this report allows for " + step.name + ". Pick another value." : "";
  }

  function sendProblem(el, name, value) {
    return planProblem([{ name: name, value: value, targets: paramTargets(el), report: driverReport(el) }]);
  }

  function formatProblem(spec, value) {
    var format = spec && Object.prototype.hasOwnProperty.call(PARAM_FORMATS, spec.format) ? PARAM_FORMATS[spec.format] : null;
    if (!format) { return ""; }
    var members = Array.isArray(value) ? value : [value];
    var misfit = members.some(function (member) { return typeof member !== "string" || !format.pattern.test(member); });
    return misfit ? "parameter '" + spec.name + "' must be " + format.usage : "";
  }

  function fitsSpec(spec, value) {
    if (!fitsDeclaration(spec, value)) { return false; }
    if (formatProblem(spec, value)) { return false; }
    var members = Array.isArray(value) ? value : [value];
    if (Array.isArray(spec.allowed)) {
      var keys = spec.allowed.map(valueKey);
      if (members.some(function (member) { return keys.indexOf(valueKey(member)) < 0; })) { return false; }
    }
    if (Array.isArray(value)) { return true; }
    if (spec.min !== undefined && spec.min !== null && typeof spec.min === typeof value && value < spec.min) { return false; }
    return !(spec.max !== undefined && spec.max !== null && typeof spec.max === typeof value && value > spec.max);
  }

  function paramDrivers(name) {
    var found = [];
    paramFilters.forEach(function (filter) {
      if (filter.isConnected && attr(filter, "param") === name && !paramAuthorProblem(filter)) { found.push(filter); }
    });
    registry.forEach(function (source) {
      if (source._shell && attr(source, "drill") === name && drillValid(source)) { found.push(source); }
    });
    return found;
  }

  function sameMembers(a, b) {
    return a.length === b.length && a.every(function (item) { return b.indexOf(item) >= 0; });
  }

  function sharesAny(a, b) {
    return a.some(function (item) { return b.indexOf(item) >= 0; });
  }

  function channelsOf(name) {
    var channels = [];
    paramDrivers(name).forEach(function (driver) {
      var targets = paramTargets(driver);
      var channel = channels.filter(function (known) { return sameMembers(known.targets, targets); })[0];
      if (!channel) {
        channel = { name: name, targets: targets, drivers: [], report: false };
        channels.push(channel);
      }
      channel.drivers.push(driver);
      if (driverReport(driver)) { channel.report = true; }
    });
    return channels;
  }

  function channelOf(el) {
    var mine = channelsOf(driverParam(el)).filter(function (channel) { return channel.drivers.indexOf(el) >= 0; })[0];
    return mine || { name: driverParam(el), targets: paramTargets(el), drivers: [el], report: driverReport(el) };
  }

  function driverState(el) {
    if (isFilterDriver(el)) {
      return el._param ? { has: el._param.has, value: el._param.applied } : { has: false, value: undefined };
    }
    return el._drill || { has: false, value: undefined };
  }

  function driverLabel(el) {
    return attr(el, "label") || driverParam(el);
  }

  function draftDirty(filter) {
    var st = filter._param;
    if (!filter.hasAttribute("multiple") || !st || !st.draft || !st.shape || !st.rendered) { return false; }
    var current = appliedValues(st).current;
    var applied = (Array.isArray(current) ? current : []).map(valueKey).sort();
    var drafted = Object.keys(st.draft).filter(function (key) { return st.draft[key]; }).sort();
    return JSON.stringify(applied) !== JSON.stringify(drafted);
  }

  function clearsOf(channel) {
    var names = [];
    channel.drivers.forEach(function (driver) {
      if (!driver._shell || clearsProblem(driver)) { return; }
      csv(attr(driver, "drill-clears")).filter(Boolean).forEach(function (name) {
        if (names.indexOf(name) < 0) { names.push(name); }
      });
    });
    return names;
  }

  function transact(origin, value) {
    var first = channelOf(origin);
    var steps = [{ name: first.name, value: value, targets: first.targets, drivers: first.drivers, report: first.report, primary: true }];
    var committed = isFilterDriver(origin) ? first.drivers.filter(function (driver) { return !isFilterDriver(driver); })[0] : null;
    var before = driverState(committed || origin);
    var changed = before.has !== (value !== undefined) || setKey(before.value) !== setKey(value);
    var seen = [first.name];
    var cleared = [];
    var queue = changed ? clearsOf(first) : [];
    while (queue.length) {
      var param = queue.shift();
      if (seen.indexOf(param) >= 0) { continue; }
      seen.push(param);
      cleared.push(param);
      channelsOf(param).forEach(function (channel) {
        steps.push({ name: channel.name, value: undefined, targets: channel.targets, drivers: channel.drivers, report: channel.report });
        queue = queue.concat(clearsOf(channel));
      });
      queue = queue.concat(clearsOf({ drivers: declaredDrivers(param) }));
    }
    var problem = channelProblem(origin, steps, cleared);
    if (problem) { return problem; }
    for (var s = 0; s < steps.length; s++) {
      for (var d = 0; d < steps[s].drivers.length; d++) {
        var driver = steps[s].drivers[d];
        var now = driverState(driver);
        var moves = now.has !== (steps[s].value !== undefined) || setKey(now.value) !== setKey(steps[s].value);
        if (!isFilterDriver(origin) && driver !== origin && moves && isFilterDriver(driver) && draftDirty(driver)) {
          return "Apply or reset your " + driverLabel(driver) + " changes first.";
        }
      }
    }
    problem = planProblem(steps);
    if (problem) { return problem; }
    commit(steps, cleared, origin);
    return "";
  }

  function channelProblem(origin, steps, cleared) {
    if (!isFilterDriver(origin) && !drillValid(origin)) { return drillProblem(origin); }
    var names = isFilterDriver(origin) ? [] : [driverParam(origin)];
    cleared.forEach(function (name) { if (names.indexOf(name) < 0) { names.push(name); } });
    for (var n = 0; n < names.length; n++) {
      var problem = declaredProblem(names[n]);
      if (problem) { return problem; }
    }
    for (var i = 0; i < steps.length; i++) {
      for (var j = i + 1; j < steps.length; j++) {
        var a = steps[i];
        var b = steps[j];
        if (a.name === b.name && sharesAny(a.targets, b.targets) && !sameMembers(a.targets, b.targets)) {
          return "Controls for " + a.name + " on this page cover overlapping sets of numbers, so it cannot be changed here";
        }
      }
      var drills = steps[i].drivers.filter(function (driver) { return !isFilterDriver(driver); });
      for (var k = 0; k < drills.length; k++) {
        var cfg = drillConfig(drills[k]);
        if (!cfg.ok && !cfg.loading) { return cfg.problem; }
      }
    }
    return "";
  }

  function drillProblem(el) {
    var cfg = drillConfig(el);
    if (cfg.problem) { return cfg.problem; }
    return el._drillMissing ? "Column " + el._drillMissing + " is not in this query's result" : "This click is turned off";
  }

  function declaredProblem(name) {
    var drivers = declaredDrivers(name);
    for (var d = 0; d < drivers.length; d++) {
      var idle = !isFilterDriver(drivers[d]) && !paramTargets(drivers[d], true).length;
      if (!isFilterDriver(drivers[d]) && !idle && !drillValid(drivers[d])) { return drillProblem(drivers[d]); }
    }
    var sets = [];
    var seen = [];
    drivers.forEach(function (driver) {
      var set = paramTargets(driver, true);
      var key = set.map(function (target) { return registry.indexOf(target); }).sort(function (x, y) { return x - y; }).join(",");
      if (seen.indexOf(key) < 0) {
        seen.push(key);
        sets.push(set);
      }
    });
    for (var i = 0; i < sets.length; i++) {
      for (var j = i + 1; j < sets.length; j++) {
        var a = sets[i];
        var b = sets[j];
        if (sharesAny(a, b) && !sameMembers(a, b)) {
          return "Controls for " + name + " on this page cover overlapping sets of numbers, so it cannot be changed here";
        }
      }
    }
    return "";
  }

  function commit(steps, cleared, origin) {
    var touched = [];
    steps.forEach(function (step) {
      if (step.report) {
        if (step.value === undefined) {
          delete reportParams[step.name];
          delete reportTypes[step.name];
        } else {
          var spec = specsOf(step.targets, step.name)[0];
          reportParams[step.name] = JSON.parse(JSON.stringify(step.value));
          reportTypes[step.name] = spec ? String(spec.type) : "";
        }
      }
      recordExplicit(step);
      step.targets.forEach(function (target) {
        target.setParam(step.name, step.value, step.report);
        if (touched.indexOf(target) < 0) { touched.push(target); }
      });
    });
    var reached = [];
    steps.forEach(function (step) { reached = reached.concat(step.drivers); });
    cleared.forEach(function (name) {
      delete reportParams[name];
      delete reportTypes[name];
      declaredDrivers(name).forEach(function (driver) {
        if (isFilterDriver(driver) || reached.indexOf(driver) >= 0) { return; }
        csv(attr(driver, "drill-for")).filter(Boolean).forEach(function (id) {
          explicitChoices.set(id + "\u0000" + name, { has: false, value: undefined });
        });
        syncDriver(driver, undefined, false);
      });
    });
    steps.forEach(function (step) {
      step.drivers.forEach(function (driver) {
        if (step.primary && driver !== origin && isFilterDriver(driver) && isFilterDriver(origin) && !drillDriven(step.name)) { return; }
        syncDriver(driver, step.value, driver === origin);
      });
    });
    schedule(touched);
  }

  function syncDriver(driver, value, origin) {
    var copy = value === undefined ? undefined : JSON.parse(JSON.stringify(value));
    if (!isFilterDriver(driver)) {
      driver._drill = { has: value !== undefined, value: copy, adopted: true };
      if (!origin) { driver._shell.status.textContent = ""; }
      paintDrill(driver);
      return;
    }
    var st = driver._param;
    if (!st) { return; }
    var moves = st.has !== (value !== undefined) || setKey(st.applied) !== setKey(value);
    var dirty = draftDirty(driver);
    st.has = value !== undefined;
    st.applied = copy;
    if (origin || !moves) { return; }
    if (!dirty) { st.draft = null; }
    if (st.shape && st.rendered) { renderParam(driver); }
  }

  function schedule(targets) {
    targets.forEach(function (target) {
      if (held.indexOf(target) < 0) { held.push(target); }
      target.hold();
    });
    if (!held.length) { return; }
    if (flushTimer) { window.clearTimeout(flushTimer); }
    flushTimer = window.setTimeout(flushHeld, DRILL_DELAY_MS);
  }

  function flushHeld() {
    flushTimer = null;
    var batch = held;
    held = [];
    batch.forEach(function (target) {
      if (registry.indexOf(target) >= 0) { target.update(); }
    });
  }

  function isDrill(el) {
    return (el.tagName === "AGNES-CHART" || el.tagName === "AGNES-TABLE") && el.hasAttribute("drill");
  }

  function drives(el, name) {
    return !!name && name !== "from" && name !== "to" && isDrill(el) && attr(el, "drill") === name && drillValid(el);
  }

  function declares(el, name) {
    return !!name && name !== "from" && name !== "to" && isDrill(el) && attr(el, "drill") === name
      && (el.tagName !== "AGNES-CHART" || attr(el, "type") === "bar");
  }

  function declaredDrivers(name) {
    return paramFilters.filter(function (filter) {
      return filter.isConnected && attr(filter, "param") === name && !paramAuthorProblem(filter);
    }).concat(registry.filter(function (source) { return !!source._shell && declares(source, name); }));
  }

  function drillValid(el) {
    if (validity.has(el)) { return validity.get(el); }
    if (!validity.size) {
      var turn = validity;
      Promise.resolve().then(function () { if (validity === turn) { validity = new Map(); } });
    }
    var cfg = drillConfig(el);
    var valid = (!!cfg.ok || !!cfg.loading) && !el._drillMissing;
    validity.set(el, valid);
    return valid;
  }

  function followFilters(el) {
    var name = attr(el, "drill");
    syncReport(el);
    paramFilters.forEach(function (filter) {
      var st = filter._param;
      if (filter.isConnected && attr(filter, "param") === name && st && st.has && paramTargets(filter).indexOf(el) >= 0) {
        el.setParam(name, st.applied, reportScope(filter));
      }
    });
  }

  function nounOf(el) {
    return el.tagName === "AGNES-CHART" ? "chart" : "table";
  }

  function drillText(value) {
    return value === "" ? "(empty)" : String(value);
  }

  function clearsLoop(start) {
    var edges = [];
    registry.forEach(function (source) {
      if (!source._shell) { return; }
      csv(attr(source, "drill-clears")).filter(Boolean).forEach(function (name) { edges.push([attr(source, "drill"), name]); });
    });
    var stack = [];
    var done = [];
    function visit(param) {
      if (stack.indexOf(param) >= 0) { return param; }
      if (done.indexOf(param) >= 0) { return ""; }
      stack.push(param);
      for (var i = 0; i < edges.length; i++) {
        if (edges[i][0] !== param) { continue; }
        var hit = visit(edges[i][1]);
        if (hit) { return hit; }
      }
      stack.pop();
      done.push(param);
      return "";
    }
    return visit(start);
  }

  function namedAnywhere(name) {
    return paramFilters.some(function (filter) { return filter.isConnected && attr(filter, "param") === name; })
      || registry.some(function (source) { return !!source._shell && attr(source, "drill") === name; });
  }

  function clearsProblem(el) {
    var names = csv(attr(el, "drill-clears")).filter(Boolean);
    for (var i = 0; i < names.length; i++) {
      if (names[i] === "from" || names[i] === "to") { return "drill-clears cannot name from or to; the period stays"; }
      if (names[i] !== attr(el, "drill") && !namedAnywhere(names[i])) {
        return "drill-clears names " + names[i] + ", which no filter, chart or table on this page sets";
      }
    }
    var loop = names.length ? clearsLoop(attr(el, "drill")) : "";
    return loop ? "drill-clears loops back to " + loop + "; a selection cannot clear itself" : "";
  }

  function scopeClash(el, name, targets) {
    var drivers = declaredDrivers(name);
    for (var i = 0; i < drivers.length; i++) {
      var other = drivers[i];
      if (other === el) { continue; }
      var theirs = paramTargets(other, true);
      if (sharesAny(theirs, targets) && !sameMembers(theirs, targets)) {
        var who = isFilterDriver(other) ? "The " + driverLabel(other) + " filter" : "Another chart or table";
        return who + " sets " + name + " on a different set of numbers; give both the same numbers or none in common";
      }
    }
    return "";
  }

  function drillDriven(name) {
    return declaredDrivers(name).some(function (driver) { return !isFilterDriver(driver); });
  }

  function filterState() {
    if (!window.Agnes || typeof window.Agnes.freshness !== "function") { return {}; }
    try { return window.Agnes.freshness() || {}; } catch (err) { return {}; }
  }

  function markOff(el, available) {
    if (available) {
      el.removeAttribute("data-agnes-filter-off");
    } else {
      el.setAttribute("data-agnes-filter-off", filterState().disconnected ? "disconnected" : "sign_in");
    }
  }

  function filterNote() {
    return filterState().disconnected ? "Reload the page to filter these numbers" : SIGN_IN;
  }

  function watchDisconnect() {
    if (disconnectWatched) { return; }
    disconnectWatched = true;
    document.addEventListener("agnes:data-disconnected", function () {
      if (filteringAvailable()) { return; }
      paramFilters.slice().forEach(function (filter) { if (filter.isConnected) { loadParam(filter); } });
      lockables.slice().forEach(function (control) { if (control.isConnected) { lockFilter(control); } });
      repaintDrills();
    });
  }

  function filteringAvailable() {
    if (!window.Agnes || typeof window.Agnes.freshness !== "function") { return true; }
    var state;
    try { state = window.Agnes.freshness() || {}; } catch (err) { return true; }
    return state.can_filter !== false;
  }

  function drillConfig(el) {
    var name = attr(el, "drill");
    if (!name) { return { problem: "Name the query parameter in drill" }; }
    if (name === "from" || name === "to") { return { problem: "from and to are set by <agnes-time-filter>, not drill" }; }
    if (el.tagName === "AGNES-CHART" && attr(el, "type") !== "bar") { return { problem: "Click to filter works on bar charts only" }; }
    if (!filteringAvailable()) { return { problem: filterNote() + " by clicking" }; }
    var targets = paramTargets(el, true);
    var shape = paramShape(el, targets);
    if (shape.loading) { return { loading: true }; }
    if (shape.error) { return { problem: shape.error }; }
    var problem = scopeClash(el, name, targets) || clearsProblem(el);
    if (problem) { return { problem: problem }; }
    return { ok: true, name: name, shape: shape, targets: targets, specs: specsOf(targets, name) };
  }

  function resetWord(cfg) {
    var shape = cfg && cfg.shape;
    return shape && shape.all && shape.known && Array.isArray(shape.def) && !shape.def.length ? "All" : "Report default";
  }

  function channelLabel(el, name) {
    var named = channelOf(el).drivers.filter(function (driver) { return isFilterDriver(driver) && attr(driver, "label"); })[0];
    return named ? attr(named, "label") : titleCase(name);
  }

  function settled(driver) {
    if (isFilterDriver(driver)) { return !!(driver._param && driver._param.adopted && driver._param.shape); }
    return !!(driver._drill && driver._drill.adopted);
  }

  function channelState(el, name, report) {
    var peers = channelOf(el).drivers.filter(function (driver) { return driver !== el && settled(driver); });
    for (var i = 0; i < peers.length; i++) {
      var state = driverState(peers[i]);
      if (state.has) { return { has: true, value: JSON.parse(JSON.stringify(state.value)) }; }
    }
    if (peers.length) { return { has: false, value: undefined }; }
    if (report && Object.prototype.hasOwnProperty.call(reportParams, name)) {
      return { has: true, value: JSON.parse(JSON.stringify(reportParams[name])) };
    }
    return report ? { has: false, value: undefined } : null;
  }

  function adoptDrill(el, cfg) {
    el._drill.adopted = true;
    el._shell.status.textContent = "";
    var state = channelState(el, cfg.name, driverReport(el));
    if (state) {
      el._drill.has = state.has;
      el._drill.value = state.value;
    }
  }

  function adoptFilter(el) {
    var st = el._param;
    st.adopted = true;
    var drilled = declaredDrivers(attr(el, "param")).some(function (driver) { return !isFilterDriver(driver); });
    if (!drilled) { return; }
    var state = channelState(el, attr(el, "param"), reportScope(el));
    if (!state || (state.has === st.has && setKey(state.value) === setKey(st.applied))) { return; }
    st.has = state.has;
    st.applied = state.value;
    st.draft = null;
  }

  function markFor(cfg, raw) {
    var converted = convertOption(raw, cfg.shape.type);
    if (!converted || converted.skip) { return null; }
    var value = converted.value;
    if (typeof value === "string" && UNSENDABLE.test(value)) { return null; }
    var candidate = cfg.shape.list ? [value] : value;
    if (!cfg.specs.every(function (spec) { return fitsSpec(spec, candidate); })) { return null; }
    return { value: value, key: valueKey(value) };
  }

  function pickedKeys(el) {
    var st = el._drill;
    if (!st || !st.has) { return []; }
    return (Array.isArray(st.value) ? st.value : [st.value]).map(valueKey);
  }

  function labelText(el, value) {
    return (Array.isArray(value) ? value : [value]).map(function (member) {
      var key = valueKey(member);
      var mark = (el._marks || []).filter(function (item) { return item.ok && item.key === key; })[0];
      return mark && mark.label !== undefined ? drillText(mark.label) : drillText(member);
    }).join(", ");
  }

  function activeIn(container) {
    var active = document.activeElement;
    return active && container && typeof container.contains === "function" && container.contains(active) ? active : null;
  }

  function walkFind(root, test) {
    var kids = root.children || [];
    for (var i = 0; i < kids.length; i++) {
      if (test(kids[i])) { return kids[i]; }
      var deeper = walkFind(kids[i], test);
      if (deeper) { return deeper; }
    }
    return null;
  }

  function refocus(container, key, fallback) {
    var match = key === undefined ? null : walkFind(container, function (item) { return item._drillKey === key; });
    var target = match || fallback;
    if (target && typeof target.focus === "function") { target.focus(); }
  }

  function shellFocus(el) {
    var shell = el._shell;
    if (!shell) { return null; }
    if (!shell.reset.hidden) { return shell.reset; }
    if (shell.choices && !shell.choices.hidden) { return shell.summary; }
    return shell.state;
  }

  function repaintCharts() {
    registry.forEach(function (source) {
      if (source._shell && source._chart) { paintDrill(source); }
    });
  }

  function watchTheme() {
    if (themeWatched) { return; }
    themeWatched = true;
    if (typeof window.matchMedia === "function") {
      var scheme = window.matchMedia("(prefers-color-scheme: dark)");
      if (scheme && typeof scheme.addEventListener === "function") { scheme.addEventListener("change", repaintCharts); }
    }
    if (typeof window.MutationObserver === "function" && document.documentElement) {
      new window.MutationObserver(repaintCharts).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class", "style"] });
    }
  }

  function drillShell(el) {
    watchFocus();
    if (el._shell) { return; }
    var controls = node("div", "agnes-drill-bar");
    var state = node("span");
    state.setAttribute("tabindex", "-1");
    var reset = node("button", null, "Reset");
    reset.type = "button";
    reset.hidden = true;
    reset.addEventListener("click", function (event) {
      if (event && event.defaultPrevented) { return; }
      drillChoose(el, undefined);
    });
    controls.appendChild(state);
    controls.appendChild(reset);
    var shell = { controls: controls, state: state, reset: reset, choices: null, summary: null, list: null, search: null, shown: null, more: null, page: 1, find: { search: "" } };
    if (el.tagName === "AGNES-CHART") {
      var choices = node("details", "agnes-drill-choices");
      var summary = node("summary", null, "Choose values");
      choices.appendChild(summary);
      var search = searchField(shell.find, function () {
        shell.page = 1;
        paintDrill(el);
      });
      var list = node("div", "agnes-filter-list");
      list.setAttribute("role", "group");
      list.setAttribute("aria-label", "Values to filter by");
      var more = node("button", null, "Show more");
      more.type = "button";
      more.hidden = true;
      more.addEventListener("click", function () {
        var first = SEARCH_SHOWN * shell.page;
        shell.page += 1;
        paintDrill(el);
        var next = list.children[first];
        if (next && typeof next.focus === "function") { next.focus(); }
      });
      var shown = node("span", "agnes-note");
      choices.appendChild(search);
      choices.appendChild(list);
      choices.appendChild(more);
      choices.appendChild(shown);
      choices.hidden = true;
      controls.appendChild(choices);
      shell.choices = choices;
      shell.summary = summary;
      shell.search = search;
      shell.list = list;
      shell.more = more;
      shell.shown = shown;
      watchTheme();
    }
    shell.note = node("span", "agnes-note");
    shell.status = node("span", "agnes-note");
    shell.status.setAttribute("role", "status");
    shell.status.setAttribute("aria-live", "polite");
    controls.appendChild(shell.note);
    controls.appendChild(shell.status);
    shell.body = node("div");
    while (el.firstChild) { el.removeChild(el.firstChild); }
    el.appendChild(controls);
    el.appendChild(shell.body);
    el._shell = shell;
    el._drill = el._drill || { has: false, value: undefined, adopted: false };
    el._marks = el._marks || [];
    el._drillMissing = "";
  }

  function settleValidity(el, valid) {
    var known = el._valid;
    el._valid = valid;
    if (known === undefined || known === valid) { return; }
    var name = attr(el, "drill");
    if (valid) {
      el._drill.adopted = false;
      if (el._selection) {
        delete el._selection.params[name];
        delete el._selection.reportNames[name];
      }
    } else {
      el._drill = { has: false, value: undefined, adopted: true };
      el._shell.status.textContent = "";
      followFilters(el);
    }
    schedule([el]);
  }

  function paintDrill(el) {
    var shell = el._shell;
    if (!shell) { return; }
    markOff(el, filteringAvailable());
    var cfg = drillConfig(el);
    var valid = drillValid(el);
    settleValidity(el, valid);
    if (cfg.ok && valid && !el._drill.adopted) { adoptDrill(el, cfg); }
    var problem = cfg.problem || (cfg.ok && el._drillMissing ? "Column " + el._drillMissing + " is not in this query's result" : "");
    var live = !!cfg.ok && !problem;
    var has = live && el._drill.has;
    var label = cfg.ok ? channelLabel(el, cfg.name) : titleCase(attr(el, "drill"));
    var word = resetWord(cfg);
    var resetFocused = !!shell.reset && document.activeElement === shell.reset;
    shell.note.textContent = problem;
    if (has) {
      shell.state.textContent = "Selected " + label + ": " + labelText(el, el._drill.value);
    } else if (live) {
      shell.state.textContent = label + ": " + word + " · " + (el.tagName === "AGNES-CHART" ? "click a bar to filter" : "click a row to filter");
    } else {
      shell.state.textContent = "";
    }
    shell.reset.hidden = !has;
    shell.reset.setAttribute("aria-label", "Reset " + label + ", back to " + word);
    var picked = live ? pickedKeys(el) : [];
    el._marks.forEach(function (mark) {
      var on = live && mark.ok && picked.indexOf(mark.key) >= 0;
      if (mark.tr) { mark.tr.className = live && mark.ok ? (on ? "agnes-drill-row agnes-drill-picked" : "agnes-drill-row") : ""; }
      if (mark.button) {
        mark.button.setAttribute("aria-pressed", on ? "true" : "false");
        mark.button.disabled = !(live && mark.ok);
      }
    });
    if (shell.choices) {
      shell.choices.hidden = !live || !el._marks.length;
      fillChoices(el, live, picked);
      paintChart(el, picked);
    }
    if (resetFocused && shell.reset.hidden) { refocus(shell.controls, undefined, shellFocus(el)); }
  }

  function fillChoices(el, live, picked) {
    var shell = el._shell;
    var list = shell.list;
    var was = activeIn(list);
    var wasKey = was ? was._drillKey : undefined;
    while (list.firstChild) { list.removeChild(list.firstChild); }
    var labels = el._marks.map(function (mark) { return drillText(mark.label); });
    shell.search.hidden = labels.length <= SEARCH_THRESHOLD;
    var query = shell.search.hidden ? "" : shell.find.search;
    var matched = [];
    labels.forEach(function (label, i) { if (!query || matchesTerms(label, query)) { matched.push(i); } });
    var limit = SEARCH_SHOWN * shell.page;
    matched.slice(0, limit).forEach(function (i) {
      var mark = el._marks[i];
      var button = node("button", "agnes-drill-pick", labels[i]);
      button.type = "button";
      button.setAttribute("aria-pressed", live && mark.ok && picked.indexOf(mark.key) >= 0 ? "true" : "false");
      button.disabled = !(live && mark.ok);
      if (!mark.ok && mark.why) { button.title = mark.why; }
      button._drillKey = mark.key;
      button.addEventListener("click", function (event) { drillPick(el, mark, event); });
      list.appendChild(button);
    });
    shell.more.hidden = matched.length <= limit;
    shell.shown.textContent = labels.length && !matched.length ? "No option matches" : matched.length > limit ? "Showing " + limit + " of " + matched.length : "";
    if (was) { refocus(list, wasKey, shell.reset.hidden ? shell.search : shell.reset); }
  }

  function selectedLine(el) {
    var style;
    try { style = window.getComputedStyle(el); } catch (err) { return ""; }
    if (!style) { return ""; }
    var read = function (name) { return typeof style.getPropertyValue === "function" ? String(style.getPropertyValue(name) || "").trim() : ""; };
    return read("--agnes-selected-line") || read("--ds-state-selected-line") || style.color || "";
  }

  function paintChart(el, picked) {
    var chart = el._chart;
    if (!chart || !chart.data || !Array.isArray(chart.data.datasets)) { return; }
    var outline = selectedLine(el);
    chart.data.datasets.forEach(function (dataset) {
      var fill = dataset.backgroundColor;
      dataset.borderWidth = el._marks.map(function (mark) { return mark.ok && picked.indexOf(mark.key) >= 0 ? 3 : 0; });
      dataset.borderColor = el._marks.map(function (mark) { return outline && mark.ok && picked.indexOf(mark.key) >= 0 ? outline : fill; });
    });
    if (typeof chart.update === "function") { chart.update("none"); }
  }

  function drillPick(el, mark, event) {
    if (event && event.defaultPrevented) { return; }
    if (!mark || !mark.ok) { return; }
    var cfg = drillConfig(el);
    if (!cfg.ok) {
      el._shell.status.textContent = cfg.problem || "";
      return;
    }
    var st = el._drill;
    var next;
    if (cfg.shape.list) {
      var members = st.has && Array.isArray(st.value) ? st.value.slice() : [];
      var at = members.map(valueKey).indexOf(mark.key);
      if (event && (event.ctrlKey || event.metaKey)) {
        if (at >= 0) { members.splice(at, 1); } else { members.push(mark.value); }
        next = members.length ? members : undefined;
      } else {
        next = st.has && members.length === 1 && at === 0 ? undefined : [mark.value];
      }
    } else {
      next = st.has && valueKey(st.value) === mark.key ? undefined : mark.value;
    }
    drillChoose(el, next);
  }

  function drillChoose(el, next) {
    var cfg = drillConfig(el);
    if (!cfg.ok || !drillValid(el)) {
      el._shell.status.textContent = cfg.problem || "";
      return;
    }
    var problem = transact(el, next);
    var label = channelLabel(el, cfg.name);
    if (problem) {
      el._shell.status.textContent = problem;
    } else if (next === undefined) {
      el._shell.status.textContent = label + ": back to " + resetWord(cfg);
    } else {
      el._shell.status.textContent = "Filtering by " + label + ": " + labelText(el, next);
    }
  }

  var CONTROL_TAGS = { A: true, BUTTON: true, INPUT: true, SELECT: true, TEXTAREA: true, LABEL: true, SUMMARY: true };

  function rowClickIgnored(event, row) {
    if (event.defaultPrevented) { return true; }
    var item = event.target;
    while (item && item !== row) {
      if (CONTROL_TAGS[item.tagName]) { return true; }
      item = item.parentNode;
    }
    var picked = typeof window.getSelection === "function" ? window.getSelection() : null;
    return !!(picked && String(picked).length);
  }

  function problemBox(el, text) {
    if (el._param) { el._param.rendered = null; }
    if (text === "Loading options") { el.setAttribute("aria-busy", "true"); } else { el.removeAttribute("aria-busy"); }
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
        if (st.has && shape.list && Array.isArray(current) && current.length > 1) { choice = "m"; }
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
      if (choice === "m") {
        var many = node("option", null, current.length + " selected");
        many.value = "m";
        many.disabled = true;
        select.appendChild(many);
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
      var problem = transact(el, value);
      if (problem) {
        select.value = choice;
        why.textContent = problem;
        return;
      }
      why.textContent = "";
      choice = picked;
    });
    if (search) { stack.appendChild(search); }
    stack.appendChild(select);
    stack.appendChild(shown);
    paramBox(el, stack, function () {
      var problem = transact(el, undefined);
      if (problem) {
        why.textContent = problem;
        return;
      }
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
      var problem = transact(el, picked());
      if (problem) {
        why.textContent = problem;
        return;
      }
      check();
    });
    fill();
    check();
    if (st.notice) {
      why.textContent = st.notice;
      st.notice = "";
    }
    if (search) { stack.appendChild(search); }
    stack.appendChild(list);
    stack.appendChild(shown);
    stack.appendChild(count);
    var actions = node("span", "agnes-filter-box");
    actions.appendChild(apply);
    actions.appendChild(why);
    paramBox(el, stack, function () {
      st.draft = null;
      st.notice = transact(el, undefined);
      renderParam(el);
    }, actions);
  }

  function renderParam(el) {
    var st = el._param;
    el.removeAttribute("aria-busy");
    if (el.hasAttribute("multiple")) { renderMultiple(el, st); } else { renderSingle(el, st); }
  }

  function loadParam(el) {
    var st = el._param;
    validity = new Map();
    st.ticket += 1;
    var ticket = st.ticket;
    var shape = paramShape(el);
    if (shape.loading || shape.error) {
      problemBox(el, shape.loading ? "Loading options" : shape.error);
      return;
    }
    if (!filteringAvailable()) {
      problemBox(el, filterNote());
      markOff(el, false);
      return;
    }
    markOff(el, true);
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
      if (!st.adopted) {
        adoptFilter(el);
        st.rendered = null;
      }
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
    el._param.adopted = false;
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
      repaintDrills();
    });
  }

  function repaintDrills() {
    validity = new Map();
    registry.slice().forEach(function (source) {
      if (source._shell) { paintDrill(source); }
    });
  }

  window.customElements.define("agnes-filter", class extends HTMLElement {
    disconnectedCallback() {
      var index = paramFilters.indexOf(this);
      if (index >= 0) { paramFilters.splice(index, 1); }
      repaintDrills();
    }

    connectedCallback() {
      installStyle();
      if (this.hasAttribute("param")) {
        connectParam(this);
        return;
      }
      var self = this;
      if (lockables.indexOf(this) < 0) { lockables.push(this); }
      var optionsQuery = attr(this, "options-query");
      if (!optionsQuery) {
        this.build(csv(attr(this, "options")).filter(Boolean), null);
        whenReady().then(function () {
          if (self.isConnected && !filteringAvailable()) { lockFilter(self); }
        });
        return;
      }
      this.build([], "Loading options");
      whenReady().then(function (available) {
        return available ? fetchQuery(optionsQuery, null, true) : normalise(null);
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
      if (!filteringAvailable()) { lockFilter(this); }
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
      if (lockables.indexOf(this) < 0) { lockables.push(this); }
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
      whenReady().then(function () {
        if (self.isConnected && !filteringAvailable()) { lockFilter(self); }
      });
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

  window.AgnesComponents = {
    version: CONTRACT_VERSION,
    unpainted: function () {
      return registry.filter(function (el) { return el._ticket !== el._paintedTicket; }).length;
    },
    bindings: function () {
      return registry.map(function (el) {
        return {
          painted: el._ticket === el._paintedTicket,
          queries: el.queries(),
          outcomes: (el._outcomes || []).map(function (outcome) { return Object.assign({}, outcome); })
        };
      });
    }
  };

  define("agnes-kpi", function (el) { return [attr(el, "query"), attr(el, "target-query")]; }, renderKpi);
  define("agnes-table", queryOf, renderTable);
  define("agnes-chart", queryOf, renderChart, destroyChart);
  define("agnes-provenance", queryOf, renderProvenance);
})();
