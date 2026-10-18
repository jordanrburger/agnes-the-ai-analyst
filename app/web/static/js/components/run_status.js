/* One vocabulary for an agent run's outcome, and one way to move the number
 * that says how many schedules need you.
 *
 * The Schedules tab and the agent builder both draw run outcomes and both let
 * a reader dismiss a run. When each page kept its own status → colour map and
 * its own badge bookkeeping, the builder called a schedule "Queued" while the
 * Schedules tab called it "Failed", and a dismissal on one page left the
 * other's count stale. Both pages load this file and draw through it.
 *
 *   runStatus.badgeHtml("failed")   -> '<span class="badge badge--danger">Failed</span>'
 *   runStatus.badgeEl("needs_input") -> <span class="badge badge--warn">Needs you</span>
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

  var TONE = {
    succeeded: "success",
    failed: "danger",
    running: "info",
    queued: "info",
    needs_input: "warn",
    needs_attention: "warn",
    cancelled: "muted",
    expired: "warn",
  };

  var WORDS = {
    needs_input: "Needs you",
    needs_attention: "Needs you",
    cancelled: "Stopped",
  };

  function label(status) {
    if (WORDS[status]) return WORDS[status];
    return String(status || "").replace(/_/g, " ").replace(/^./, function (c) {
      return c.toUpperCase();
    });
  }

  function tone(status) {
    return TONE[status] || "muted";
  }

  function badgeEl(status) {
    var el = document.createElement("span");
    el.className = "badge badge--" + tone(status);
    el.textContent = label(status);
    return el;
  }

  function badgeHtml(status) {
    var span = badgeEl(status);
    return span.outerHTML;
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
    TONE: TONE,
    tone: tone,
    label: label,
    badgeEl: badgeEl,
    badgeHtml: badgeHtml,
    setAttentionCount: setAttentionCount,
    refreshAttentionCount: refreshAttentionCount,
  };
})();
