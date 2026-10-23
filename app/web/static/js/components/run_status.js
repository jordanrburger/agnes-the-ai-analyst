/* One vocabulary for an agent run's outcome, and one way to move the number
 * that says how many schedules need you.
 *
 * The Schedules tab and the agent builder both draw run outcomes and both let
 * a reader dismiss a run. When each page kept its own status → colour map and
 * its own badge bookkeeping, the builder called a schedule "Queued" while the
 * Schedules tab called it "Failed", and a dismissal on one page left the
 * other's count stale. Both pages load this file and draw through it.
 *
 *   runStatus.setAttentionCount(3)  -> the rail badge, the Schedules tab's count
 *                                      and the Agents row's spoken label, all 3
 *   runStatus.refreshAttentionCount() -> re-read the count from the server, then set it
 *
 * The server-rendered Last run cell (agents_schedules.html, `act_last_run`)
 * spells the same map in Jinja; tests/test_web_agents_schedules.py pins the
 * two to the same pairs.
 */
(function () {
  "use strict";

  var SHAPE = {
    "needs-you": "triangle-alert",
    stuck: "triangle-alert",
    failed: "octagon-alert",
    running: "loader-circle",
  };

  var COLOUR = {
    "needs-you": "warning",
    stuck: "warning",
    failed: "destructive",
    running: "info",
    ready: "success",
  };

  var WORDS = {
    "needs-you": "Needs you",
    failed: "Failed",
    stuck: "Running too long",
    running: "Running",
    found: "Found something",
    "nothing-new": "Nothing new",
    ready: "Ready",
    scheduled: "Hasn't run yet",
    stopped: "Stopped",
    paused: "Paused",
    draft: "Draft",
    unavailable: "Unavailable",
  };

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function sentence(word) {
    var text = String(word || "")
      .replace(/_/g, " ")
      .trim();
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  function outcome(status, reportKind) {
    if (status === "running") return { tone: "running", label: WORDS.running };
    if (status === "queued") return { tone: "running", label: "Queued" };
    if (status === "cancelled") return { tone: "stopped", label: WORDS.stopped };
    if (status === "failed" || status === "error" || reportKind === "problem") {
      return { tone: "failed", label: WORDS.failed };
    }
    if (
      status === "needs_input" ||
      status === "needs_attention" ||
      status === "expired" ||
      reportKind === "question"
    ) {
      return { tone: "needs-you", label: WORDS["needs-you"] };
    }
    if (reportKind === "none") return { tone: "nothing-new", label: WORDS["nothing-new"] };
    var finished = status === "succeeded" || status === "completed";
    if (finished && reportKind === null) return { tone: "found", label: "Finished" };
    if (finished || reportKind === "findings") return { tone: "found", label: WORDS.found };
    return { tone: "stopped", label: sentence(status) };
  }

  function label(status) {
    return outcome(status).label;
  }

  function tone(status) {
    return outcome(status).tone;
  }

  function mark(markTone, word, opts) {
    var o = opts || {};
    var shape = SHAPE[markTone];
    var glyph = shape
      ? '<svg class="ds-icon status-mark__shape' +
        (markTone === "running" ? " status-mark__spin" : "") +
        '" aria-hidden="true"><use href="#' +
        shape +
        '"/></svg>'
      : markTone === "found"
        ? '<span class="status-mark__dot" aria-hidden="true"></span>'
        : "";
    return (
      '<span class="status-mark' +
      (o.klass ? " " + o.klass : "") +
      '" data-tone="' +
      markTone +
      '" data-colour="' +
      (COLOUR[markTone] || "neutral") +
      '"' +
      (o.title ? ' title="' + esc(o.title) + '"' : "") +
      (o.attrs || "") +
      ">" +
      glyph +
      '<span class="status-mark__label">' +
      esc(word || WORDS[markTone] || "") +
      "</span></span>"
    );
  }

  function markHtml(status, reportKind) {
    var o = outcome(status, reportKind);
    return mark(o.tone, o.label);
  }

  function setAttentionCount(n) {
    n = Math.max(0, n | 0);
    var shown = n < 10 ? String(n) : "9+";
    var spoken = n === 1 ? "1 schedule needs you" : n + " schedules need you";
    var count = document.querySelector(".tab-strip__count");
    if (count) {
      if (n) {
        count.textContent = shown;
        count.setAttribute("aria-label", spoken);
      } else {
        count.remove();
      }
    }
    var rail = document.querySelector("#nav-agents .rail-i-attn");
    if (rail) {
      if (n) rail.textContent = shown;
      else rail.remove();
    }
    var link = document.getElementById("nav-agents");
    if (link) {
      if (n) link.setAttribute("aria-label", "Agents — " + spoken);
      else link.removeAttribute("aria-label");
    }
  }

  function refreshAttentionCount() {
    return fetch("/api/v1/agent-runs/attention?limit=1", { credentials: "same-origin" })
      .then(function (r) {
        return r.ok ? r.json() : null;
      })
      .then(function (d) {
        if (d && typeof d.count === "number") setAttentionCount(d.count);
        return d ? d.count : null;
      })
      .catch(function () {
        return null;
      });
  }

  window.runStatus = {
    WORDS: WORDS,
    outcome: outcome,
    tone: tone,
    label: label,
    mark: mark,
    markHtml: markHtml,
    setAttentionCount: setAttentionCount,
    refreshAttentionCount: refreshAttentionCount,
  };
})();
