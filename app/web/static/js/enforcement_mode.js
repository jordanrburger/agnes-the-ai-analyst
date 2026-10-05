(function () {
  "use strict";

  var WIDEN = "enforcement_mode_would_widen";

  var REASON_TEXT = {
    passthrough_blocked_by_materialized:
      "Passthrough cannot apply while these BigQuery tables are materialized (a saved server-side copy).",
    passthrough_blocked_by_ducklake_file_catalog:
      "Passthrough is not available while the DuckLake analytics catalog is a DuckDB file.",
    local_copy_forbidden:
      "This BigQuery table reads as each person, so Agnes cannot keep a synced copy of it.",
    enforcement_mode_would_widen:
      "This change makes BigQuery tables read with the service identity instead of each person's own access.",
    enforcement_change_in_progress:
      "Another change to BigQuery access is being saved right now.",
  };

  var LABELS = { service: "Service", passthrough: "Passthrough" };

  window.enforcementModeLabel = function (mode) {
    return LABELS[mode] || LABELS.service;
  };

  window.enforcementRefusalText = function (detail) {
    if (!detail || typeof detail !== "object" || !REASON_TEXT[detail.reason]) return null;
    var parts = [REASON_TEXT[detail.reason]];
    if (Array.isArray(detail.tables) && detail.tables.length) {
      parts.push("Tables: " + detail.tables.join(", ") + ".");
    }
    if (detail.hint) parts.push(detail.hint);
    return parts.join(" ");
  };

  function widenMessage(detail) {
    var tables = Array.isArray(detail.tables) ? detail.tables : [];
    var n = tables.length;
    var lines = [
      n + " BigQuery table" + (n === 1 ? "" : "s") +
        " would stop reading as each person and read with the connection's service identity instead.",
      "People may then see rows and columns BigQuery denies them.",
      "",
    ];
    tables.forEach(function (t) { lines.push("    " + t); });
    lines.push("");
    lines.push("Apply the change anyway?");
    return lines.join("\n");
  }

  function askToWiden(detail) {
    var opts = {
      title: "Widen BigQuery access?",
      message: widenMessage(detail),
      confirmText: "Yes, widen access",
      cancelText: "Cancel",
      danger: true,
    };
    if (typeof window.confirmModal === "function") return window.confirmModal(opts);
    return Promise.resolve(window.confirm(opts.title + "\n\n" + opts.message));
  }

  function isWidenRefusal(res) {
    return res.status === 409 && res.data && res.data.detail && res.data.detail.reason === WIDEN;
  }

  window.isWidenRefusal = isWidenRefusal;
  window.askToWiden = askToWiden;

  window.sendWithWidenConfirm = async function (url, options) {
    var opts = options || {};
    var method = opts.method || "POST";
    var hasBody = opts.payload !== undefined && opts.payload !== null;

    async function send(target, body) {
      var init = { method: method, credentials: "include" };
      if (body !== null) {
        init.headers = { "Content-Type": "application/json" };
        init.body = JSON.stringify(body);
      }
      var r = await fetch(target, init);
      var data = await r.json().catch(function () { return {}; });
      return { ok: r.ok, status: r.status, data: data };
    }

    var res = await send(url, hasBody ? opts.payload : null);
    if (!isWidenRefusal(res)) return res;

    var proceed = await askToWiden(res.data.detail);
    if (!proceed) return { ok: false, status: res.status, data: res.data, cancelled: true };

    if (hasBody) return send(url, Object.assign({}, opts.payload, { confirm_widen: true }));
    return send(url + (url.indexOf("?") === -1 ? "?" : "&") + "confirm_widen=true", null);
  };
})();
