/* =====================================================================
 * agent_schedules.js — /agents/schedules.
 *
 * The table itself is SERVER-RENDERED (agents_schedules.html), so this file
 * owns only the two things a server render cannot: opening a row to see that
 * schedule's run history, and the row menu.
 *
 * Run history loads on DEMAND. Rendering it for every schedule up front would
 * be one request per row for detail most readers never open — and the row
 * already answers the question they came with ("did the last one work"), so
 * the history is the follow-up, not the answer.
 *
 * Loaded with `defer` (not a module), like every other page script here.
 * ===================================================================== */
(function () {
  "use strict";

  var RUNS_SHOWN = 5;

  /** Relative time, matching what the rest of the product says. `datetime.js`
   *  hydrates `<time data-hydrated="1">` elsewhere; the rows this file builds
   *  are created after that pass, so they format their own. */
  function when(iso) {
    if (!iso) return "";
    var then = new Date(iso);
    if (isNaN(then)) return "";
    var secs = Math.round((Date.now() - then.getTime()) / 1000);
    var future = secs < 0;
    var n = Math.abs(secs);
    var out;
    if (n < 60) out = "just now";
    else if (n < 3600) out = Math.round(n / 60) + "m";
    else if (n < 86400) out = Math.round(n / 3600) + "h";
    else out = Math.round(n / 86400) + "d";
    if (out === "just now") return out;
    return future ? "in " + out : out + " ago";
  }

  function duration(ms) {
    if (ms === null || ms === undefined) return "";
    var s = Math.round(ms / 1000);
    if (s < 60) return s + "s";
    return Math.floor(s / 60) + "m " + (s % 60) + "s";
  }

  function cost(usd) {
    if (usd === null || usd === undefined) return "";
    // Two decimals reads as money; a run costing $0.004 shows as $0.01 rather
    // than as a row of zeroes, which is the honest rounding for a figure
    // whose point is "is this expensive" rather than "what exactly".
    // Under a cent says so rather than rounding UP to one: ten runs at $0.004
    // rendered as "$0.01" each read as $0.10 against a real $0.04, which
    // inverts the only question this figure is here to answer.
    return usd < 0.01 ? "<$0.01" : "$" + usd.toFixed(2);
  }

  /** The outcome badge — drawn by the shared vocabulary
   *  (components/run_status.js) so this page and the builder colour and name
   *  a status the same way. */
  function badge(status) {
    return window.runStatus.badgeEl(status);
  }

  function cell(cls, text) {
    var el = document.createElement("span");
    if (cls) el.className = cls;
    // textContent throughout: a summary is model output and an error message
    // can carry anything a warehouse driver put in it.
    el.textContent = text || "";
    return el;
  }

  /** One run's line. */
  function runRow(run) {
    var row = document.createElement("div");
    row.className = "act-run";
    row.dataset.runId = run.id || "";

    var status = document.createElement("span");
    status.appendChild(badge(run.status));
    row.appendChild(status);

    row.appendChild(cell("act-when", when(run.started_at)));
    row.appendChild(cell("act-run-num", duration(run.duration_ms)));
    row.appendChild(cell("act-run-num", cost(run.cost_usd)));

    // The agent's own sentence about what it did, else why it did not. A
    // failed run's error IS the summary as far as a reader is concerned, and
    // putting it here rather than only in the transcript matters — see below.
    // …and for a run waiting on someone, what it is waiting about: the
    // question it asked, or the tool call that was refused.
    var failed = run.status === "failed";
    var text = run.summary || run.error_message || run.attention_reason || (failed ? "Failed with no message" : "");
    row.appendChild(cell("act-run-sum", text));

    // A run that failed never got far enough to write a conversation, so
    // there is nothing to open — and nothing is offered. The empty slot says
    // it; a grey "No transcript" on every such line was noise that made a
    // history read as a list of things missing. The error rides on the row.
    var tail = document.createElement("span");
    tail.className = "act-run-tail";
    // A run WAITING on someone gets the way to stop waiting, right next to the
    // thing it is waiting about. Acknowledging does not change what the run
    // did — a failed run stays failed — it records that a person has seen it,
    // so the rail badge stops asking.
    if (run.asks_owner) {
      var ack = document.createElement("button");
      ack.type = "button";
      ack.className = "act-run-ack";
      ack.textContent = "Dismiss";
      ack.title = "Stop this run asking for attention. It keeps its status.";
      ack.addEventListener("click", function () {
        ack.disabled = true;
        acknowledge(run).then(function (ok) {
          if (ok) {
            settleDismissed(ack);
          } else {
            ack.disabled = false;
            ack.textContent = "Couldn’t dismiss";
          }
        });
      });
      tail.appendChild(ack);
    } else if (run.cleared_by === "later_success") {
      // Nobody dismissed it: a later run of this schedule succeeded, so it
      // stopped asking on its own. Said, so a failure that no longer lights
      // the badge does not look like one somebody forgot to deal with.
      var cleared = cell("act-run-nolink", "Cleared by a later run");
      cleared.title = "A later run of this schedule succeeded, so this one stopped asking for attention. It keeps its status.";
      tail.appendChild(cleared);
    }
    // The one next step for a failed or waiting run (`fix` from the server,
    // `src.agent_runs.fix_for`). A link that is only "open the conversation"
    // is left to the transcript link beside it, which already says that.
    var fix = run.fix;
    // A question with no conversation to answer it in: nothing can reply to
    // this run, so the step that helps is the schedule's prompt — say there
    // what the agent asked, and the next run has no need to.
    // A question: the prompt is what answers every run after this one, so it
    // is offered whether or not the run has a conversation (the transcript
    // link beside it is where THIS run gets its answer) — the same pair the
    // Needs-you card shows.
    if (run.status === "needs_input" && run.asks_owner && run.agent_id && run.trigger_ref) {
      var edit = document.createElement("a");
      edit.className = "act-fix";
      edit.href = "/agents?open=" + encodeURIComponent(run.agent_id) + "&section=schedules&schedule=" +
        encodeURIComponent(run.trigger_ref) + "&focus=prompt";
      edit.textContent = "Edit the prompt →";
      edit.title = "Put the answer in the schedule’s prompt, so the next runs don’t need to ask.";
      // After "Answer in chat" (appended later), as on the card: this run
      // first, the runs after it second.
      edit.style.order = "2";
      tail.appendChild(edit);
    } else if (run.asks_owner && fix && fix.kind !== "conversation" && fix.kind !== "agent") {
      // Only while the run still asks: once a later run succeeded (or someone
      // dismissed it) "Try again" beside "Cleared by a later run" offered to
      // redo what had already worked.
      if (fix.kind === "retry") {
        var again = document.createElement("button");
        again.type = "button";
        again.className = "act-fix act-fix--retry";
        // The verb alone, as on the Needs-you card: the reason is this row's
        // own text, one column to the left.
        again.textContent = fix.label.split(" — ")[0];
        again.title = fix.label + ". Runs it once now; the next scheduled run is not moved.";
        again.addEventListener("click", function () {
          var row = document.querySelector('.act-row[data-schedule-id="' + run.trigger_ref + '"]');
          if (row) runNow(row);
        });
        tail.appendChild(again);
      } else if (fix.href) {
        var go = document.createElement("a");
        go.className = "act-fix";
        go.href = fix.href;
        go.textContent = fix.label.split(" — ")[0] + " →";
        go.title = fix.label;
        tail.appendChild(go);
      } else if (viewerIsAdmin()) {
        // An admin's to fix, and the reader is one: where to fix it, not
        // "ask an admin".
        var cfg = document.createElement("a");
        cfg.className = "act-fix";
        cfg.href = "/admin/server-config#cfg-s-chat";
        cfg.textContent = (/daily AI budget/.test(fix.label) ? "Raise the daily budget" : "Open server settings") + " →";
        cfg.title = fix.label;
        tail.appendChild(cfg);
      } else {
        tail.appendChild(cell("act-fix act-fix--note", fix.label));
      }
    }
    if (run.session_id) {
      var a = document.createElement("a");
      a.className = "act-run-link";
      a.href = "/chat?session=" + encodeURIComponent(run.session_id);
      // A question still waiting is answered there, so the link says that.
      var waiting = run.status === "needs_input" && run.asks_owner;
      a.textContent = waiting ? "Answer in chat →" : "Open transcript →";
      if (waiting) a.title = "Reply in this run’s conversation to get its result. Later runs will ask again unless the prompt answers it.";
      tail.appendChild(a);
    }
    // No Reconnect here on purpose. The connection warning belongs to the
    // NEXT run (the Next run cell, and the card above the table) — a past run
    // that failed for its own reason ("budget exhausted") must not be given a
    // fix that implies a cause nobody established.
    row.appendChild(tail);
    return row;
  }

  /** Mark a run seen. One implementation for both entry points — the row menu
   *  and the button inside an opened history — so they cannot drift. */
  function acknowledgeRun(slug, runId) {
    if (!slug || !runId) return Promise.resolve(false);
    return fetch(
      "/api/v1/agents/" + encodeURIComponent(slug) + "/runs/" + encodeURIComponent(runId) + "/acknowledge",
      { method: "POST", credentials: "same-origin" }
    )
      .then(function (r) {
        return r.ok;
      })
      .catch(function () {
        return false;
      });
  }

  /** The history list's own Dismiss. The run knows its schedule
   *  (`trigger_ref`) but not its agent slug, so that is read off the row. */
  function acknowledge(run) {
    var row = document.querySelector('[data-schedule-id="' + run.trigger_ref + '"][data-agent-slug]');
    if (!row) return Promise.resolve(false);
    return acknowledgeRun(row.dataset.agentSlug, run.id).then(function (ok) {
      // Keep the row's own mark and every count in step — the DOM half only,
      // since the call above is the same acknowledgement.
      if (ok) noteRowDismissed(row, run.id);
      return ok;
    });
  }

  /** A Dismiss button that has done its job. */
  function settleDismissed(button) {
    var body = button.closest("[data-act-runs-body]");
    button.replaceWith(cell("act-run-nolink", "Dismissed"));
    recountOlderCaption(body);
  }

  /** The "N still asking for you" caption over the older runs counts the
   *  Dismiss buttons still live under it; after one is pressed it says one
   *  fewer, and goes quiet when the last one does — a caption still saying
   *  "2" over one button and one "Dismissed" was the panel arguing with itself. */
  function recountOlderCaption(body) {
    var cap = body && body.querySelector(".act-runs-cap");
    if (!cap || !/still asking/.test(cap.textContent)) return;
    var left = 0, el = cap.nextElementSibling;
    while (el && !el.classList.contains("act-runs-cap")) {
      if (el.querySelector(".act-run-ack")) left++;
      el = el.nextElementSibling;
    }
    if (left === 0) cap.textContent = "Dismissed — older than the runs below";
    else cap.textContent = left === 1 ? "Still asking for you — older than the runs below" : left + " still asking for you — older than the runs below";
  }

  /** The ids of this schedule's runs still asking for the reader. */
  function askingIds(row) {
    return (row.dataset.attentionRunIds || "").split(",").filter(Boolean);
  }

  /** `hadRun` is what the collapsed row already told the reader, from
   *  `data-has-run`. An empty list means two different things depending on it,
   *  and only one of them is "nothing happened" — saying that over a row whose
   *  own Last run column reads "Succeeded 4d ago" makes the page argue with
   *  itself, and the reader has no way to tell which half to believe. */
  /** Column names over the run grid — the same device the table above uses,
   *  so a reader scans the runs the way they scan the schedules: down a
   *  column, not across a row of unlabeled numbers. */
  function runHead() {
    var head = document.createElement("div");
    head.className = "act-run act-run--head";
    head.setAttribute("aria-hidden", "true");
    ["Outcome", "When", "Took", "Cost", "What happened", ""].forEach(function (label, i) {
      head.appendChild(cell(i === 2 || i === 3 ? "act-run-num" : null, label));
    });
    return head;
  }

  function render(body, runs, hadRun, older, page) {
    body.textContent = "";
    if (!runs.length && !(older && older.length)) {
      body.appendChild(cell(null, hadRun
        ? "Couldn’t find this schedule’s run history, though it has run. Reload to try again."
        : "This schedule hasn’t run yet. Its first run is the next cadence tick."));
      return;
    }
    // Unseen failures OLDER than the recent runs, first. Without this a run
    // that failed six successes ago was counted by the badge and reachable
    // from nowhere: the row said "Succeeded", the history showed five green
    // lines, and the number stayed. Its own caption, so it cannot be misread
    // as one of the recent runs — and the only caption the panel carries: the
    // column header names the list, and "Last 5 runs" over it said nothing
    // the header and the rows did not.
    body.appendChild(runHead());
    if (older && older.length) {
      var ocap = document.createElement("p");
      ocap.className = "act-runs-cap";
      ocap.textContent = older.length === 1
        ? "Still asking for you — older than the runs below"
        : older.length + " still asking for you — older than the runs below";
      body.appendChild(ocap);
      older.forEach(function (r) {
        body.appendChild(runRow(r));
      });
      if (runs.length) {
        var rcap = document.createElement("p");
        rcap.className = "act-runs-cap";
        rcap.textContent = "Recent";
        body.appendChild(rcap);
      }
    }
    if (!runs.length) return;
    var list = document.createElement("div");
    list.className = "act-run-list";
    runs.forEach(function (r) {
      list.appendChild(runRow(r));
    });
    body.appendChild(list);
    // Tens of runs: the page shows the newest few and the list continues on
    // request, a page at a time, in place — the reader who wants last month's
    // run scrolls into it here rather than being sent to another page.
    if (page && page.has_more && page.next_cursor) body.appendChild(moreRuns(list, page, runs.length + (older ? older.length : 0)));
  }

  /** "Show 6 older runs": the number still behind the rows on screen, from
   *  the row's total (`data-run-count`) less what is shown. A page flag can
   *  only say "more"; a reader deciding whether to look wants to know how far
   *  back the list goes. Falls back to the plain phrase when the total is
   *  unknown or has moved since the page was drawn. */
  function olderLabel(total, shown) {
    var n = total - shown;
    if (!(total > 0) || n <= 0) return "Show older runs";
    return "Show " + n + " older run" + (n === 1 ? "" : "s");
  }

  function moreRuns(list, page, shown) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "act-run-more";
    btn.textContent = olderLabel(page.total, shown);
    btn.addEventListener("click", function () {
      btn.disabled = true;
      btn.textContent = "Loading…";
      fetch(page.url + "&cursor=" + encodeURIComponent(page.next_cursor), { credentials: "same-origin" })
        .then(function (r) {
          if (!r.ok) throw new Error("HTTP " + r.status);
          return r.json();
        })
        .then(function (d) {
          ((d && d.data) || []).forEach(function (r) {
            list.appendChild(runRow(r));
            shown++;
          });
          if (d && d.has_more && d.next_cursor) {
            page.next_cursor = d.next_cursor;
            btn.disabled = false;
            btn.textContent = olderLabel(page.total, shown);
          } else {
            btn.remove();
          }
        })
        .catch(function () {
          btn.disabled = false;
          btn.textContent = "Couldn’t load older runs — try again";
        });
    });
    return btn;
  }

  /** Runs still asking for the reader that the recent-runs page did not
   *  include, each fetched by id — the row already knows which ids those are
   *  (`data-attention-run-ids`), so this is bounded by how many are unseen,
   *  not by how far back the history goes. A fetch that fails drops that run
   *  from the list rather than the whole history. */
  function loadOlderAsking(row, recent) {
    var have = {};
    recent.forEach(function (r) {
      have[r.id] = true;
    });
    var missing = askingIds(row).filter(function (id) {
      return !have[id];
    });
    var slug = encodeURIComponent(row.dataset.agentSlug);
    return Promise.all(
      missing.map(function (id) {
        return fetch("/api/v1/agents/" + slug + "/runs/" + encodeURIComponent(id), { credentials: "same-origin" })
          .then(function (r) {
            return r.ok ? r.json() : null;
          })
          .catch(function () {
            return null;
          });
      })
    ).then(function (rs) {
      return rs.filter(Boolean);
    });
  }

  /** Fetch a schedule's runs. Failure is stated, never rendered as "no runs" —
   *  an empty history and an unreachable one are different facts, and the
   *  quiet one is the misleading one. */
  function load(body, row, hadRun) {
    var slug = row.dataset.agentSlug;
    var scheduleId = row.dataset.scheduleId;
    var url =
      "/api/v1/agents/" +
      encodeURIComponent(slug) +
      "/runs?trigger_kind=schedule&trigger_ref=" +
      encodeURIComponent(scheduleId) +
      "&limit=" +
      RUNS_SHOWN;
    return fetch(url, { credentials: "same-origin" })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (d) {
        var recent = (d && d.data) || [];
        return loadOlderAsking(row, recent).then(function (older) {
          render(body, recent, hadRun, older, {
            url: url,
            has_more: !!(d && d.has_more),
            next_cursor: d && d.next_cursor,
            total: parseInt(row.dataset.runCount, 10) || 0,
          });
        });
      })
      .catch(function () {
        body.textContent = "";
        body.appendChild(cell(null, "Couldn’t load this schedule’s runs. Reload to try again."));
      });
  }

  /** Turn the table's server-rendered UTC stamps into the relative form the
   *  rest of the product uses. Server-rendered so the page is READABLE with no
   *  JS at all (an absolute UTC time is a true answer, just a colder one); the
   *  `data-hydrated="1"` on each keeps the GLOBAL datetime.js hydrator off
   *  them, because this page wants "in 13h", not "2026-09-16 06:00". */
  function hydrateTimes(root) {
    var nodes = (root || document).querySelectorAll("time[data-act-when], time[data-act-since]");
    Array.prototype.forEach.call(nodes, function (node) {
      var iso = node.getAttribute("datetime");
      if (node.hasAttribute("data-act-next") && overdue(node, iso)) return;
      if (node.hasAttribute("data-act-since")) {
        var label = since(iso);
        if (label) {
          node.title = node.textContent.trim();
          node.textContent = label;
        }
        return;
      }
      var rel = when(iso);
      if (!rel) return;
      // The absolute time becomes the tooltip rather than being thrown away:
      // "in 13h" is what you scan, "2026-09-16 06:00 UTC" is what you act on
      // when you need to tell someone when it will happen.
      node.title = node.textContent.trim();
      node.textContent = rel;
    });
  }

  /** "since Mon 09:00" / "since 12 Sep": the START of a run of problems, in
   *  the reader's own time. A relative "since 3d ago" reads as a typo, and a
   *  weekday is what people say about the last few days. */
  function since(iso) {
    var then = new Date(iso);
    if (isNaN(then)) return "";
    var days = (Date.now() - then.getTime()) / 86400000;
    try {
      var time = then.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
      var today = new Date();
      var yesterday = new Date(today.getTime() - 86400000);
      if (then.toDateString() === today.toDateString()) return time + " today";
      if (then.toDateString() === yesterday.toDateString()) return "yesterday " + time;
      if (days < 6) return then.toLocaleDateString(undefined, { weekday: "short" }) + " " + time;
      return then.toLocaleDateString(undefined, { day: "numeric", month: "short" });
    } catch (e) {
      return "";
    }
  }

  /** A Next run that is already in the past. "Next run: 2d ago" is a
   *  sentence that contradicts itself, and it only happens one way: the sweep
   *  checks every minute and advances the time even when it backlogs a run,
   *  so a next run minutes late means nothing has been checking. Inside the
   *  grace window it is simply about to go, and says so. Returns true when it
   *  rendered the cell itself. */
  var OVERDUE_GRACE_SECS = 5 * 60;
  function overdue(node, iso) {
    var then = new Date(iso);
    if (isNaN(then)) return false;
    var late = Math.round((Date.now() - then.getTime()) / 1000);
    if (late < 0) return false;
    node.title = node.textContent.trim();
    if (late < OVERDUE_GRACE_SECS) {
      node.textContent = "Due now";
      return true;
    }
    node.textContent = "Overdue";
    node.classList.add("act-overdue");
    node.title =
      "Was due " + when(iso) + " (" + node.title + "). Agnes checks schedules every minute, " +
      "so a run this late usually means the scheduler is not running.";
    return true;
  }

  /** Pause or resume a schedule, in place. The action a person wants at 9am
   *  when they see a schedule that failed overnight — stop it doing that again
   *  while they look into it. PATCH is the same route the builder uses. */
  function setEnabled(row, enabled) {
    return fetch(
      "/api/v1/agents/" +
        encodeURIComponent(row.dataset.agentSlug) +
        "/schedules/" +
        encodeURIComponent(row.dataset.scheduleId),
      {
        method: "PATCH",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: enabled }),
      }
    ).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      // Re-read rather than patching the row by hand: pausing changes the Next
      // run cell too (a paused schedule has none), and the server is what
      // decides that. One reload is cheaper than replicating the rule here.
      saveView();
      window.location.reload();
    });
  }

  /** Clear a row's "nobody has seen this" mark, and the count that includes it.
   *  Acknowledging says a person looked; it does not rewrite what the run did,
   *  so the row stays Failed and simply stops asking. */
  /** The DOM half, with no request of its own — the history list's Dismiss has
   *  already made the call by the time it needs this, and calling again would
   *  POST the same acknowledgement twice. */
  /** The Last run cell's "N earlier need you" note, its words and tooltip. */
  function setNote(note, older) {
    note.textContent = older + " earlier need" + (older === 1 ? "s" : "") + " you";
    note.title = older + " earlier run" + (older === 1 ? "" : "s") + " of this schedule still need" +
      (older === 1 ? "s" : "") + " you. Open the row to see " + (older === 1 ? "it" : "them") + ".";
  }

  function noteRowDismissed(row, runId) {
    var before = askingIds(row);
    var left = before.filter(function (id) {
      return id !== runId;
    });
    if (left.length === before.length) return; // not one this row was counting
    row.dataset.attentionRunIds = left.join(",");
    // The COUNT is the server's, not the length of the id list: the page is
    // handed at most a page of asking runs per owner, so a schedule with more
    // unseen runs than that still asks after every listed one is dismissed.
    var remaining = Math.max(0, (parseInt(row.dataset.attentionCount, 10) || before.length) - 1);
    row.dataset.attentionCount = String(remaining);
    // The Last run cell's "· N earlier need you" counts the unseen runs OTHER
    // than the newest one, which the badge beside it already describes.
    var note = row.querySelector("[data-attn-note]");
    if (note) {
      var older = remaining - (left.indexOf(row.dataset.lastRunId) >= 0 ? 1 : 0);
      if (older > 0) {
        setNote(note, older);
      } else {
        note.remove();
      }
    }
    if (!remaining) {
      row.classList.remove("act-row--attn");
      row.removeAttribute("data-needs-attention");
      // The FILTER reads the row too: "Needs you" matched this row through
      // `data-state`, the sort pinned it through `data-attn`, and the menu's
      // count said how many rows answer to it. A dismissed row that stayed in
      // all three was a filter that showed a row with nothing asking on it.
      row.dataset.state = (row.dataset.state || "")
        .split("|")
        .filter(function (t) { return t && t !== "attention"; })
        .join("|");
      row.removeAttribute("data-attn");
      var opener = row.querySelector(".act-open");
      if (opener && opener.getAttribute("aria-label")) {
        opener.setAttribute("aria-label", opener.getAttribute("aria-label").replace(", needs you", ""));
      }
      var optCount = document.querySelector('#act-filter-menu [data-opt-count="attention"]');
      if (optCount) optCount.textContent = String(Math.max(0, (parseInt(optCount.textContent, 10) || 0) - 1));
      if (toolbar) toolbar.refresh();
      // The number counts SCHEDULES asking, not runs: it moves when this
      // row's last asking run is dismissed, not on every one — one schedule
      // failing nightly against one dead token is one problem.
      setAttentionTotal(attentionTotal() - 1);
      // …and the Needs-you panel loses this schedule's line, whichever door
      // the Dismiss came through (the line, the row menu, or a run inside the
      // opened history). One bookkeeping path, so the panel cannot disagree.
      removeNeedsLine(row.dataset.scheduleId);
    }
  }

  /** The page's number, kept in ONE place (`data-attention-total`, on the
   *  count line) and restated in two: the rail badge and the Schedules tab's
   *  count. They are the same fact — the rail's "2" is the reason the reader
   *  is here — so a Dismiss that moved one and not the other left a number
   *  pointing at nothing until the next page load, which is exactly what the
   *  first user to try it saw. */
  function attentionTotal() {
    var p = document.querySelector("[data-attention-total]");
    return p ? parseInt(p.getAttribute("data-attention-total"), 10) || 0 : 0;
  }

  function setAttentionTotal(n) {
    n = Math.max(0, n);
    var p = document.querySelector("[data-attention-total]");
    if (p) p.setAttribute("data-attention-total", String(n));
    // The tab's count, the rail badge and the Agents row's spoken label: the
    // same number on every page, moved by the one shared function the
    // builder uses too, so a reader who dismissed here carries no stale
    // number to the next page.
    window.runStatus.setAttentionCount(n);
  }

  /** Dismiss what is asking — one schedule's runs, or (no id) everything —
   *  in ONE request. The server clears exactly the set the badge counts and
   *  answers with the badge's number afterwards (`count`), which is the
   *  authoritative total: resolves `{ok, count}`. */
  function acknowledgeAttention(scheduleId) {
    return fetch("/api/v1/agent-runs/attention/acknowledge", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(scheduleId ? { schedule_id: scheduleId } : {}),
    })
      .then(function (r) {
        return r.ok ? r.json() : null;
      })
      .then(function (d) {
        return d ? { ok: true, count: d.count } : { ok: false };
      })
      .catch(function () {
        return { ok: false };
      });
  }

  /** The DOM half of a row whose every asking run was just dismissed: the
   *  row's own marks through `noteRowDismissed` (one bookkeeping path for
   *  every way in), and any open history's Dismiss buttons settled rather
   *  than left to POST the same acknowledgement again. */
  function settleRowDismissed(row) {
    // Every caller has cleared the WHOLE schedule on the server (one
    // acknowledge per schedule, or a success that superseded them all), so
    // the row's count is exactly the ids it still lists: no unlisted run is
    // left asking, and the last id takes the row to zero.
    row.dataset.attentionCount = String(askingIds(row).length);
    askingIds(row).forEach(function (id) {
      noteRowDismissed(row, id);
      var shown = row.parentNode && row.parentNode.querySelector('.act-run[data-run-id="' + id + '"] .act-run-ack');
      if (shown) settleDismissed(shown);
    });
  }

  /** The row menu's Dismiss: every run of this schedule still asking, not
   *  only the newest — a menu that cleared one of two and left the dot on
   *  would be a control that looks like it worked. One request, so it can no
   *  longer half-succeed. */
  function dismissRow(row) {
    return acknowledgeAttention(row.dataset.scheduleId).then(function (res) {
      if (!res.ok) return false;
      settleRowDismissed(row);
      setAttentionTotal(res.count);
      return true;
    });
  }

  /** Drop one schedule's line from the Needs-you panel, keep its count and
   *  "Show N more" honest, and remove the panel once nothing is left. */
  function removeNeedsLine(scheduleId) {
    var panel = document.getElementById("act-needs");
    if (!panel || !scheduleId) return;
    var line = panel.querySelector('[data-needs-schedule="' + scheduleId + '"]');
    if (!line) return;
    line.remove();
    var lines = panel.querySelectorAll("[data-needs-schedule]");
    if (!lines.length) {
      panel.remove();
      return;
    }
    // A hidden line moves up into the gap, so the panel keeps showing five
    // while more are waiting.
    var shown = panel.querySelectorAll("[data-needs-schedule]:not([hidden])").length;
    var more = panel.querySelector("[data-needs-more]");
    var hidden = panel.querySelectorAll("[data-needs-schedule][hidden]");
    if (more && shown < NEEDS_SHOWN && hidden.length) hidden[0].hidden = false;
    hidden = panel.querySelectorAll("[data-needs-schedule][hidden]");
    if (more) {
      if (hidden.length) more.textContent = "Show " + hidden.length + " more";
      else more.remove();
    }
    var n = lines.length;
    var count = panel.querySelector("[data-needs-count]");
    if (count) count.textContent = String(n);
    var noun = panel.querySelector("[data-needs-noun]");
    if (noun) noun.textContent = n === 1 ? "schedule needs" : "schedules need";
  }

  var NEEDS_SHOWN = 5;

  function rowFor(scheduleId) {
    return document.querySelector('.act-row[data-schedule-id="' + scheduleId + '"]');
  }

  /** The Needs-you panel's controls. Every Dismiss goes through the same
   *  request and the same row bookkeeping as the table's own, so a line, its
   *  row, the tab and the rail can never disagree. */
  function wireNeeds() {
    var panel = document.getElementById("act-needs");
    if (!panel) return;

    panel.addEventListener("click", function (ev) {
      var t = ev.target;
      var one = t.closest && t.closest("[data-needs-dismiss]");
      if (one) {
        one.disabled = true;
        var id = one.getAttribute("data-needs-dismiss");
        acknowledgeAttention(id).then(function (res) {
          if (!res.ok) {
            one.disabled = false;
            one.textContent = "Couldn’t dismiss — try again";
            return;
          }
          var row = rowFor(id);
          if (row) settleRowDismissed(row);
          removeNeedsLine(id); // no-op when the row bookkeeping already did it
          setAttentionTotal(res.count);
        });
        return;
      }
      if (t.closest && t.closest("[data-needs-dismiss-all]")) {
        var all = t.closest("[data-needs-dismiss-all]");
        var n = panel.querySelectorAll("[data-needs-schedule]").length;
        var ask = n === 1 ? "Dismiss this schedule?" : "Dismiss all " + n + " schedules?";
        if (!window.confirm(ask + " Their runs stay in the history with their status.")) return;
        all.disabled = true;
        acknowledgeAttention(null).then(function (res) {
          if (!res.ok) {
            all.disabled = false;
            all.textContent = "Couldn’t dismiss — try again";
            return;
          }
          Array.prototype.forEach.call(document.querySelectorAll(".act-row[data-attention-run-ids]"), function (row) {
            if (askingIds(row).length) settleRowDismissed(row);
          });
          var left = document.getElementById("act-needs");
          if (left) left.remove();
          setAttentionTotal(res.count);
          if (window.appToast) window.appToast({ msg: "Dismissed. The runs stay in each schedule’s history.", kind: "success" });
        });
        return;
      }
      if (t.closest && t.closest("[data-needs-more]")) {
        Array.prototype.forEach.call(panel.querySelectorAll("[data-needs-overflow]"), function (li) {
          li.hidden = false;
        });
        t.closest("[data-needs-more]").remove();
        return;
      }
      var retry = t.closest && t.closest("[data-needs-run-now]");
      if (retry) {
        var target = rowFor(retry.getAttribute("data-needs-run-now"));
        if (!target || retry.disabled) return;
        // The button answers for itself: "Running…" while the run is out, and
        // back to "Try again" if it could not start or did not succeed. A
        // success removes the whole line (the row bookkeeping does it).
        var label = retry.lastChild.textContent;
        retry.disabled = true;
        retry.lastChild.textContent = "Starting…";
        runNow(target, function (started, run) {
          if (!started || (run && run.status !== "succeeded")) {
            retry.disabled = false;
            retry.lastChild.textContent = label;
          } else if (!run) {
            retry.lastChild.textContent = "Running…";
          }
        });
        return;
      }
      var open = t.closest && t.closest("[data-needs-open]");
      if (open) {
        var row = rowFor(open.getAttribute("data-needs-open"));
        if (!row) return;
        // A filter that hides the row would make this a click that scrolls to
        // nothing — show everything that needs you first.
        if (row.hidden && toolbar) toolbar.setFacet("state", "attention", true);
        var btn = row.querySelector(".act-open");
        if (btn && !btn.disabled && btn.getAttribute("aria-expanded") !== "true") btn.click();
        row.scrollIntoView({ block: "start", behavior: "smooth" });
        if (btn) btn.focus({ preventScroll: true });
      }
    });
  }

  /** `#schedule-<id>` (the builder's "History →") opens that schedule's row
   *  with its runs, scrolled into view — the answer to "how has THIS one been
   *  doing" without hunting a table for it. A filter hiding the row is
   *  cleared first. */
  function openFromHash() {
    var m = /^#schedule-(.+)$/.exec(window.location.hash || "");
    if (!m) return;
    var id = decodeURIComponent(m[1]);
    var row = document.querySelector('.act-row[data-schedule-id="' + id.replace(/"/g, "") + '"]');
    if (!row) return;
    if (row.hidden && toolbar) toolbar.setFacet("state", "all", true);
    var btn = row.querySelector(".act-open");
    if (btn && !btn.disabled && btn.getAttribute("aria-expanded") !== "true") btn.click();
    // After the page has fully loaded: the browser's scroll restoration and
    // late page scripts otherwise put the page back where it was a moment
    // after this ran.
    function go() {
      setTimeout(function () {
        row.scrollIntoView({ block: "start" });
      }, 80);
    }
    if (document.readyState === "complete") go();
    else window.addEventListener("load", go, { once: true });
  }

  /** The toolbar's "New schedule" menu (several agents): open on click,
   *  close on a second click, Escape, or a click anywhere else. Each item is a
   *  plain link into that agent's builder. */
  function wireNewSchedule() {
    var btn = document.getElementById("act-new-btn");
    var menu = document.getElementById("act-new-menu");
    if (!btn || !menu) return;
    function set(open) {
      menu.hidden = !open;
      btn.setAttribute("aria-expanded", open ? "true" : "false");
      if (open) {
        var first = menu.querySelector("[role=menuitem]");
        if (first) first.focus();
      }
    }
    btn.addEventListener("click", function () { set(menu.hidden); });
    document.addEventListener("click", function (e) {
      // `contains`, not `===`: a click lands on the label or caret INSIDE the
      // button, and comparing to the button itself closed the menu the same
      // click had just opened.
      if (!menu.hidden && !menu.contains(e.target) && !btn.contains(e.target)) set(false);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !menu.hidden) {
        set(false);
        btn.focus();
      }
    });
  }

  /** The Last run cell, re-drawn from one run — used while a Run now is in
   *  flight and once it lands, so the row says what is happening without a
   *  reload. Keeps any "N earlier need you" note under it. */
  function paintLastRun(row, run) {
    var cellEl = row.cells && row.cells[3];
    if (!cellEl) return;
    var note = cellEl.querySelector("[data-attn-note]");
    cellEl.textContent = "";
    cellEl.appendChild(badge(run.status));
    var t = document.createElement("time");
    t.className = "act-when";
    t.dateTime = run.started_at || "";
    t.textContent = " " + (when(run.started_at) || "just now");
    cellEl.appendChild(t);
    // This run is the row's newest now, so the note counts every asking run
    // but it: the run the badge used to describe has become an "earlier" one.
    row.dataset.lastRunId = run.id || "";
    var older = askingIds(row).filter(function (id) {
      return id !== row.dataset.lastRunId;
    }).length;
    if (!older) return;
    if (!note) {
      note = document.createElement("span");
      note.className = "act-attn-note";
      note.setAttribute("data-attn-note", "");
    }
    setNote(note, older);
    cellEl.appendChild(note);
  }

  // `needs_input` settles too: the run is waiting on a person, and polling it
  // as "Running" for ten minutes hid the question it asked.
  var TERMINAL = { succeeded: 1, failed: 1, needs_attention: 1, needs_input: 1, cancelled: 1, expired: 1 };

  /** Poll one run until it lands, then say how it went. Every 3 seconds, for
   *  up to ten minutes — past that the row keeps "Running" and the reader can
   *  reload; a run that long is not something to watch in a toast. */
  function followRun(slug, runId, onDone) {
    var tries = 0;
    function tick() {
      tries += 1;
      fetch("/api/v1/agents/" + encodeURIComponent(slug) + "/runs/" + encodeURIComponent(runId), {
        credentials: "same-origin",
      })
        .then(function (r) {
          return r.ok ? r.json() : null;
        })
        .then(function (run) {
          if (run && TERMINAL[run.status]) return onDone(run);
          if (tries < 200) setTimeout(tick, 3000);
        })
        .catch(function () {
          if (tries < 200) setTimeout(tick, 3000);
        });
    }
    setTimeout(tick, 2000);
  }

  /** Run now (scheduled-agents UX plan, Task 8): the schedule once, outside
   *  its cadence, which the server leaves untouched. The row shows Running at
   *  once and its result when it lands; an opened history reloads. */
  function runNow(row, onSettle) {
    // `onSettle(started, run)`: a caller with its own control (the Needs-you
    // line's button) hears whether the run started and, later, how it landed.
    var settle = typeof onSettle === "function" ? onSettle : function () {};
    var slug = row.dataset.agentSlug;
    var name = (row.querySelector(".act-name") || {}).textContent || "the schedule";
    fetch(
      "/api/v1/agents/" + encodeURIComponent(slug) + "/schedules/" + encodeURIComponent(row.dataset.scheduleId) + "/runs",
      { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: "{}" }
    )
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (body) {
          return { status: r.status, body: body };
        });
      })
      .then(function (res) {
        if (res.status === 409) {
          if (window.appToast) window.appToast({ msg: name + " is already running.", kind: "info" });
          settle(false);
          return;
        }
        if (res.status !== 202 || !res.body.run_id) {
          if (window.appToast) window.appToast({ msg: "Couldn’t start " + name + " — try again.", kind: "error" });
          settle(false);
          return;
        }
        paintLastRun(row, { status: "running", started_at: new Date().toISOString() });
        if (window.appToast) window.appToast({ msg: "Started " + name + ". Its result will show on this row.", kind: "info" });
        settle(true);
        followRun(slug, res.body.run_id, function (run) {
          paintLastRun(row, run);
          settle(true, run);
          // A success clears the schedule's earlier failures on the server
          // (they stay in its history as cleared), so the row, its Needs-you
          // line and the badge follow here rather than on the next reload.
          if (run.status === "succeeded") settleRowDismissed(row);
          window.runStatus.refreshAttentionCount().then(function (n) {
            if (typeof n === "number") setAttentionTotal(n);
          });
          if (typeof row._reloadRuns === "function") row._reloadRuns();
          var ok = run.status === "succeeded";
          if (window.appToast) {
            window.appToast({
              msg: ok ? name + " succeeded." : name + " " + String(run.status).replace(/_/g, " ") + (run.error_message ? ": " + run.error_message : "."),
              kind: ok ? "success" : "error",
            });
          }
        });
      })
      .catch(function () {
        if (window.appToast) window.appToast({ msg: "Couldn’t start " + name + " — try again.", kind: "error" });
        settle(false);
      });
  }

  function viewerIsAdmin() {
    var wrap = document.querySelector(".act-table-wrap");
    return !!wrap && wrap.getAttribute("data-viewer-admin") === "1";
  }

  function runsAvailable() {
    var wrap = document.querySelector(".act-table-wrap");
    return !wrap || wrap.getAttribute("data-runs-available") !== "0";
  }

  function menuFor(row) {
    if (!window.chatRowMenu) return null;
    var name = (row.querySelector(".act-name") || {}).textContent || "this schedule";
    // A FUNCTION, not an array: both of these follow the row's live state —
    // Dismiss disappears once dismissed, Pause becomes Resume — and a snapshot
    // taken when the menu was built would go on offering the action that was
    // just taken.
    return window.chatRowMenu.trigger({
      label: name,
      actions: function () {
        // The schedule's own switch, NOT `act-row--paused`. That class means
        // "this row is dormant", which a schedule held back by a DRAFT agent
        // also is — with its switch still on. Reading the class offered
        // "Resume" on a schedule nobody had paused, and the PATCH behind it
        // would have set `enabled: true` on something already enabled: a
        // control that claims to fix the row and changes nothing.
        var paused = row.dataset.enabled === "0";
        var needs = row.dataset.needsAttention === "1";
        return [
        // No Reconnect in the menu: it acts on a connection, not on this
        // schedule, and the card above the table carries it once for all.
        // Reachable from the ROW, not only from inside its opened history: the
        // reader arrived here because something needs them, and the action that
        // answers that must not be two clicks behind a disclosure — which on an
        // instance with no run history was a disclosure they could not even open.
        needs
          ? {
              id: "dismiss",
              label: "Dismiss all runs of this schedule",
              run: function () {
                dismissRow(row).then(function (ok) {
                  if (ok) return;
                  // The inline button says "Couldn’t dismiss" in place; the
                  // menu has closed by now, so the row says it instead — a
                  // menu that closed and changed nothing looked like it worked.
                  var last = row.cells && row.cells[3];
                  if (last && !last.querySelector(".act-attn-note--err")) {
                    var err = document.createElement("span");
                    err.className = "act-attn-note act-attn-note--err";
                    err.textContent = "Couldn’t dismiss — try again";
                    last.appendChild(err);
                  }
                  if (window.appToast) window.appToast({ msg: "Couldn’t dismiss — try again.", kind: "error" });
                });
              },
            }
          : null,
        // Only where a run can be recorded and followed: on a deployment
        // without run history the server refuses Run now (a typed 501), and
        // offering a control that always fails is worse than not offering it.
        runsAvailable()
          ? {
              id: "run-now",
              label: "Run now",
              run: function () {
                runNow(row);
              },
            }
          : null,
        {
          id: "toggle",
          label: paused ? "Resume" : "Pause",
          run: function () {
            setEnabled(row, paused);
          },
        },
        {
          id: "open",
          label: "Edit schedule",
          run: function () {
            // Editing and deleting live in the builder, which owns the form and
            // its validation — a second editor here would be a second set of
            // rules to keep in step. But land ON the agent rather than on the
            // card grid: "/agents" alone meant finding the agent again, opening
            // it, then expanding a collapsed Schedules section, to reach the row
            // you were already looking at.
            // …and straight into THIS schedule's edit form (`&schedule=`), not
            // just its section: the reader chose "Edit" on one row.
            var id = row.dataset.agentId;
            window.location.href = id
              ? "/agents?open=" + encodeURIComponent(id) + "&section=schedules&schedule=" +
                encodeURIComponent(row.dataset.scheduleId || "")
              : "/agents";
          },
        },
        ];
      },
    });
  }

  /** The shared toolbar (filter_toolbar.js), reading the attributes the
   *  template put on each `.act-row`. Two things the engine cannot know about
   *  this table: a schedule is TWO rows (its row and its runs panel), so a
   *  hidden schedule's panel must go with it and a visible one's must keep
   *  whatever open/closed state the reader left it in; and rows that need the
   *  reader stay on top through every sort — that band is the table's shape,
   *  the reason the badge sent anyone here, not one order among several. */
  var toolbar = null;
  var VIEW_KEY = "agnes.schedules.view";

  /** Search, filters and sort are page state the toolbar keeps in the DOM.
   *  Pausing a schedule reloads the page (the server decides the Next run
   *  cell), and a reload that came back to the whole list threw away the
   *  narrowing the reader was in the middle of. Kept across that one reload,
   *  and only that one: a fresh visit starts from everything. */
  function saveView() {
    try {
      var facets = {};
      Array.prototype.forEach.call(document.querySelectorAll("#act-filter-menu input[data-facet]:checked"), function (i) {
        if (i.value === "all") return;
        var key = i.getAttribute("data-facet");
        (facets[key] = facets[key] || []).push(i.value);
      });
      var search = document.getElementById("act-search");
      var sort = document.getElementById("act-sort");
      sessionStorage.setItem(VIEW_KEY, JSON.stringify({
        q: search ? search.value : "",
        facets: facets,
        sort: sort ? sort.value : "",
      }));
    } catch (e) { /* private mode: the view is simply not kept */ }
  }
  function restoreView() {
    var raw = null;
    try { raw = sessionStorage.getItem(VIEW_KEY); sessionStorage.removeItem(VIEW_KEY); } catch (e) { return; }
    if (!raw || !toolbar) return;
    var v;
    try { v = JSON.parse(raw); } catch (e) { return; }
    var search = document.getElementById("act-search");
    if (search && v.q) search.value = v.q;
    Object.keys(v.facets || {}).forEach(function (key) {
      (v.facets[key] || []).forEach(function (val) { toolbar.setFacet(key, val, true); });
    });
    var sort = document.getElementById("act-sort");
    if (sort && v.sort && sort.value !== v.sort) toolbar.setSort(v.sort);
    toolbar.apply();
  }

  /** `?show=attention` (the /agents notice's Review, an agent card's "needs
   *  you" line) opens the page already narrowed to that state. Applied AFTER
   *  the remembered view so a link someone followed wins over what the page
   *  last looked like; an unknown or empty-for-this-page value is ignored
   *  rather than leaving a filter that shows nothing. */
  function applyUrlView() {
    var show = null;
    try { show = new URLSearchParams(window.location.search).get("show"); } catch (e) { return; }
    if (!show || !toolbar) return;
    var opt = document.querySelector('#act-filter-menu input[name="act-state"][value="' + show.replace(/[^a-z_]/g, "") + '"]');
    if (!opt) return;
    toolbar.setFacet("state", opt.value, true);
    toolbar.apply();
  }

  /** The prompt is one line; "More" shows only when that line is actually
   *  cut, which can only be measured once the panel is on screen. Unfolds in
   *  place and folds back — the row's height is the reader's choice. */
  function revealPromptToggle(panel) {
    var text = panel.querySelector(".act-prompt-t");
    var more = panel.querySelector("[data-act-prompt-more]");
    if (!text || !more || more.dataset.wired) return;
    more.dataset.wired = "1";
    var prompt = more.closest(".act-prompt");
    if (text.scrollWidth > text.clientWidth + 1) more.hidden = false;
    more.addEventListener("click", function () {
      var full = prompt.classList.toggle("act-prompt--full");
      more.textContent = full ? "Less" : "More";
      more.setAttribute("aria-expanded", full ? "true" : "false");
    });
  }

  function wireToolbar() {
    if (!window.FilterToolbar || !document.getElementById("act-search")) return;
    toolbar = window.FilterToolbar.init({
      rows: ".act-table .act-row",
      search: { el: "#act-search", attr: "data-search" },
      facets: [
        // One of N, resting on "all", which every row carries — so nothing
        // chips until the reader narrows, and Clear returns to the whole list.
        { key: "state", attr: "data-state", label: "Show", multi: true, exclusive: true, whenEmpty: ["all"] },
        { key: "agent", attr: "data-agent", label: "Agent" },
      ],
      filterBtn: "#act-filter-btn",
      menu: "#act-filter-menu",
      chips: "#act-chips",
      sort: {
        el: "#act-sort",
        keys: { next: "data-next", last: "data-last", name: "data-name", agent: "data-agent-name" },
        pinFirst: "data-attn",
      },
      count: { el: "#act-count", noun: "schedule" },
      noResults: "#act-noresults",
      onApply: function () {
        if (window.chatRowMenu) window.chatRowMenu.close();
        var visible = 0;
        Array.prototype.forEach.call(document.querySelectorAll(".act-table .act-row"), function (row) {
          if (!row.hidden) visible++;
          var btn = row.querySelector(".act-open");
          var panel = btn && document.getElementById(btn.getAttribute("aria-controls"));
          if (!panel) return;
          panel.hidden = row.hidden || btn.getAttribute("aria-expanded") !== "true";
        });
        // With every row filtered out the table is a header over nothing; the
        // engine shows the nothing-found panel, and the header goes with the rows.
        var wrap = document.querySelector(".act-table-wrap");
        if (wrap) wrap.hidden = visible === 0;
      },
    });
  }

  function wire() {
    hydrateTimes(document);
    // The reader's own time beside a UTC cadence (components/cadence_time.js).
    if (window.cadenceLocal) {
      Array.prototype.forEach.call(document.querySelectorAll("[data-act-cadence]"), function (el) {
        // Converted for the row's next run, not today (daylight saving).
        var row = el.closest(".act-row");
        var next = row && row.dataset.next && row.dataset.next !== "9999" ? row.dataset.next : null;
        el.textContent = window.cadenceLocal(el.textContent, next);
      });
    }
    wireToolbar();
    restoreView();
    applyUrlView();
    wireNeeds();
    wireNewSchedule();
    var rows = document.querySelectorAll(".act-row");
    Array.prototype.forEach.call(rows, function (row) {
      // The MENU first, and unconditionally. It used to be wired after the
      // early return below, so on an instance that cannot show run outcomes —
      // where the disclosure button is disabled — every row lost Pause, Resume
      // and Open agent too. "This row cannot expand" and "this row has no
      // actions" are different facts, and pausing a schedule that is failing
      // is the MOST useful thing on the page, not the least.
      var slot = row.querySelector(".act-menu-slot");
      var menu = menuFor(row);
      if (slot && menu) slot.appendChild(menu);

      var btn = row.querySelector(".act-open");
      if (!btn || btn.disabled) return;
      var panel = document.getElementById(btn.getAttribute("aria-controls"));
      if (!panel) return;
      var body = panel.querySelector("[data-act-runs-body]");
      var loaded = false;

      // A Run now that lands re-reads an OPEN history; a closed one simply
      // fetches fresh the next time it is opened.
      row._reloadRuns = function () {
        if (btn.getAttribute("aria-expanded") === "true") load(body, row, true);
        else loaded = false;
      };
      btn.addEventListener("click", function () {
        var open = btn.getAttribute("aria-expanded") === "true";
        btn.setAttribute("aria-expanded", open ? "false" : "true");
        panel.hidden = open;
        // The row and its opened history are one group: the row's own divider
        // goes while the history is open (the history carries the group's),
        // so the eye reads row + runs as one thing, not a row with a box under it.
        row.classList.toggle("act-row--open", !open);
        if (!open) revealPromptToggle(panel);
        // Fetched once per row and kept. Re-opening a row is a re-read of
        // something the reader just looked at, not a request for fresher data
        // — and a reload is one keystroke away when they do want that.
        if (!open && !loaded) {
          loaded = true;
          load(body, row, row.dataset.hasRun === "1");
        }
      });
    });
    // Last: the rows' disclosure buttons are wired only in the loop above.
    openFromHash();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", wire);
  } else {
    wire();
  }
})();
