/* issue_pages.js — /me/issues (mode "mine") and /admin/issues (mode
 * "admin"): list, filter, open-detail, comment and (admin only) resolve.
 *
 * Both pages are static shells (app/web/templates/me_issues.html,
 * admin_issues.html + the shared _issue_detail_drawer.html) — every byte of
 * data on screen comes from the EXISTING JSON API, never a new route:
 *
 *   GET  /api/issues/mine?status=&limit=      (mode "mine")
 *   GET  /api/admin/issues?status=&limit=     (mode "admin")
 *   GET  /api/issues/{id}                     (both — owner-or-admin)
 *   POST /api/issues/{id}/comments            (both)
 *   POST /api/admin/issues/{id}/resolve       (mode "admin" only)
 *   POST /api/admin/issues/{id}/unlink-external  (mode "admin" only)
 *   GET  /api/issues/{id}/screenshot          (both — plain <img>, cookie
 *                                               auth, when screenshot_path
 *                                               is set)
 *
 * `?report=<ref>` on either page opens one report straight from a link (an
 * email, a Slack mirror, a colleague's paste) — through the drawer that is
 * already there, not a second route or a second panel. See "Deep link" below.
 *
 * DOM is built with createElement/textContent throughout, never innerHTML,
 * for anything a reporter typed (title, body, comment text, the reporter's
 * own email) — the same rule issue_report.js follows for its fallback
 * textarea. See docs/superpowers/specs/2026-09-09-issue-reporting-step1-
 * design.md.
 *
 * Comment bodies are the one exception to "plain text", and they keep the
 * rule anyway: js/issue_markdown.js parses the small markdown dialect to an
 * AST of plain objects and builds the nodes itself, so no HTML string is
 * produced here either. Both halves of the thread go through it — a reply
 * synced from the support tracker and the reporter's own comment are the
 * same dialect, and rendering only one of them would leave one thread
 * disagreeing with itself about what its own words mean.
 */
(function () {
  "use strict";

  var root = document.getElementById("iss-page");
  if (!root) return;

  var MODE = root.getAttribute("data-mode") === "admin" ? "admin" : "mine";
  var IS_ADMIN = MODE === "admin";
  // Whether this instance has a support tracker that classifies reports at
  // all. `external_category` has one writer — the inbound push — so without
  // one the column is blank on every row for ever. Server-decided
  // (app/web/router.py::_support_tracker_categorizes) and stamped onto the
  // shell, so the header cell and the body cells read the same fact; the
  // alternative, deciding it from the rows currently on screen, would drop
  // the column whenever the reporter filtered to a page with nothing
  // triaged on it yet.
  var SHOW_CATEGORY = root.getAttribute("data-category") === "1";
  var LIST_URL = IS_ADMIN ? "/api/admin/issues" : "/api/issues/mine";

  // ── Comment attachments ───────────────────────────────────────────────
  //
  // Three numbers and one table, all of them the SERVER's, restated here
  // because the browser has to refuse a file before spending a request on
  // it. Each has a guard holding it to its Python original
  // (tests/test_issue_comment_uploads_js.py) — a cap that drifted low would
  // refuse files the server accepts, and one that drifted high would spend a
  // 3 MB upload to be told no.
  var MAX_UPLOADS = 5;
  var MAX_UPLOAD_BYTES = 3500000;
  // The transport type, not the file's. See app/api/issues.py's
  // `post_comment_upload` docstring: it is what puts the request outside
  // what a cross-origin form can forge, which is why there is no CSRF token.
  var UPLOAD_CONTENT_TYPE = "application/octet-stream";
  // `app/api/issues.py::_INLINE_MEDIA_TYPES`. An allowlist, and `image/svg+xml`
  // is deliberately absent on both sides: an SVG is a document that can carry
  // script. Everything outside it renders as a link that NAMES the file —
  // measured on the tracker side, a non-image drawn as a picture is a tile
  // with no filename and no way to fetch what it stands for.
  var INLINE_MEDIA_TYPES = {
    "image/png": 1,
    "image/jpeg": 1,
    "image/gif": 1,
    "image/webp": 1,
    "image/avif": 1,
    "image/bmp": 1,
  };

  // "active", not "open": the filter is exact equality server-side, so a
  // report the tracker moved to `awaiting_customer` would drop out of the
  // default view: the one state that asks the reporter to reply would be the
  // one they never see. `active` is every status that is not resolved.
  var state = { status: "active" };
  var currentDetailId = null;
  //: Which OPENING of the drawer is current. The id alone is not enough to
  //: identify a response's owner: close a report while its GET is in flight
  //: and reopen the same one, and the stale response matches `currentDetailId`
  //: again — then lands its older snapshot over whatever the second opening
  //: has since fetched or the user has since posted (#2402). Bumped on every
  //: open and on close, so a response is only ever applied to the opening
  //: that asked for it.
  var detailGeneration = 0;
  //: Same idea for the list. Clicking Resolved then Open starts two fetches;
  //: responses need not arrive in request order, so without this the older
  //: one could repaint the table while the newer filter stays highlighted —
  //: a view that silently contradicts the selected status (#2402).
  var listGeneration = 0;
  // The full row last rendered in the drawer, `comments` included — kept so
  // a resolve response (which carries no `comments` key: it's `repo.get()`,
  // not the `GET /api/issues/{id}` shape) can be MERGED onto it rather than
  // replacing it and silently wiping the visible thread.
  var currentDetailRow = null;

  // The identifier a reporter can quote. `external_key` is the support
  // tracker's own key, set only once the outbound send has LANDED — until
  // then (and for every report filed before the tracker was connected) there
  // is no ticket to name and the local `#42` is the whole truth. Never a
  // placeholder in between: a key rendered before the send lands promises a
  // ticket nobody can open.
  function issueRef(row) {
    return row.external_key || "#" + row.number;
  }

  // The tracker's own classification, applied at triage. Null renders as
  // NOTHING rather than a default. Null is not one state: a report filed
  // minutes ago has not been triaged yet, and a legacy row predates the
  // tracker sending a category at all. Neither has a verdict, and a stand-in
  // label would be this row inventing the one nobody reached.
  function categoryLabel(row) {
    return row.external_category || "";
  }

  function toast(kind, msg) {
    if (window.appToast) window.appToast({ kind: kind, msg: msg });
  }

  // Same reader as data_sources_page.js / admin_extraction.js: a FastAPI
  // `detail` is a string on some paths, a structured `{error, message}` on
  // ours (app/api/issues.py::_err) — read both so a 409's exact wording
  // (which admin resolved it, and when) reaches the toast rather than a
  // generic "something went wrong".
  function detailMessage(body, fallback) {
    var detail = body && body.detail;
    if (detail && typeof detail === "object") return detail.message || detail.error || fallback;
    return detail || fallback;
  }

  function relTime(iso) {
    return window.AgnesTime ? window.AgnesTime.formatRelative(iso) : iso || "";
  }

  function absTime(iso) {
    return window.AgnesTime ? window.AgnesTime.formatDateTime(iso) : iso || "";
  }

  function el(tag, opts) {
    var e = document.createElement(tag);
    opts = opts || {};
    if (opts.className) e.className = opts.className;
    if (opts.text != null) e.textContent = opts.text;
    if (opts.attrs) {
      Object.keys(opts.attrs).forEach(function (k) {
        e.setAttribute(k, opts.attrs[k]);
      });
    }
    return e;
  }

  // Render one comment body through the markdown renderer, into a container
  // that is emptied first (`renderDetail` repaints the same drawer).
  //
  // The fallback is plain text, never innerHTML: if issue_markdown.js failed
  // to load, a thread of unrendered markdown is exactly what this page
  // showed before it existed, and `.iss-comment-body` keeps its `pre-wrap`
  // so the newlines still survive. Read off `window` at call time rather
  // than captured at load, so the two `defer` scripts' order is not a thing
  // that can silently break the thread.
  // The try/catch is not decoration. `renderComment` is called from inside
  // `renderDetail` and from `submitComment`'s success path, both of which sit
  // under a `.catch` meant for a DEAD CONNECTION — so a throw in here used to
  // be reported as one. In the submit case that is a toast saying "Couldn't
  // post the comment" about a comment the server answered 201 for and did
  // store, which invites the reporter to post it again. One body that cannot
  // be parsed must cost that body its formatting, nothing more.
  function renderMarkdownInto(target, text) {
    target.textContent = "";
    var md = window.AgnesIssueMarkdown;
    if (!md && window.console) {
      // Both tags are `defer` in document order, so the only way to get here
      // is a 404 or a syntax error on issue_markdown.js. The thread still
      // reads, but somebody should know the asset is missing.
      console.warn("issue_markdown.js did not load — comment bodies render as plain text.");
    }
    if (md) {
      try {
        target.appendChild(md.render(text || ""));
        return;
      } catch (e) {
        target.textContent = "";
      }
    }
    target.textContent = text || "";
  }

  // A markdown table is built inside `.data-table-wrap`, whose "there is
  // more this way" edge fade is wired by js/table_scroll_cue.js at DOM
  // ready — which is long before any of these wrappers exist, since the
  // whole thread is built from the API after load. That module exposes
  // `scan()` for exactly this case. Called once per repaint rather than
  // once per body: it is a querySelectorAll over the page, and doing it per
  // comment would make a twenty-comment thread do it twenty times.
  //
  // Guarded and wrapped for the reason `renderMarkdownInto` is: the thread
  // has to render whether or not a decoration's script loaded, and a throw
  // in here would surface as "Couldn't post the comment" about a comment
  // the server already stored.
  function rescanTableCues() {
    var cue = window.AgnesTableScrollCue;
    if (!cue || !cue.scan) return;
    try {
      cue.scan();
    } catch (e) {
      // A cue is a decoration. Nothing about the thread depends on it.
    }
  }

  // The reply box is a plain <textarea> in the template, and
  // js/issue_editor.js may mount a markdown editor over it. Reading, writing
  // and focusing all go through the editor when one is mounted.
  //
  // **Reading used to skip the bridge**, on the grounds that the editor
  // mirrors every keystroke into `textarea.value` so `submitComment` could
  // read the property it always did. That made one update listener the only
  // thing between what the reporter typed and what the tracker received: if
  // it threw or mis-gated, the box showed the reply on screen and posted
  // whatever the hidden textarea last held, silently. The editor is
  // progressive enhancement, which protects against the bundle failing to
  // MOUNT, not against a mounted editor whose listener is broken. Reading
  // from the editor makes the mirror a convenience again.
  //
  // Read off `window` at call time, for the reason `renderMarkdownInto` is:
  // the script tags are `defer` in document order, and a 404 on one of them
  // must leave the box working rather than the page throwing.
  /** What the reporter actually typed: the editor when one is live. */
  function commentValue(box) {
    var editor = window.AgnesIssueEditor;
    if (editor && editor.active()) {
      var text = editor.getValue();
      if (text !== null && text !== undefined) return text;
    }
    return box ? box.value : "";
  }

  function setCommentValue(text) {
    var box = document.getElementById("iss-comment-body");
    if (!box) return;
    box.value = text;
    var editor = window.AgnesIssueEditor;
    if (editor && editor.active()) editor.setValue(text);
  }

  function focusCommentBox() {
    var editor = window.AgnesIssueEditor;
    if (editor && editor.active()) {
      editor.focus();
      return;
    }
    var box = document.getElementById("iss-comment-body");
    if (box) box.focus();
  }

  // The destination for a link whose URL this page did not choose, or null
  // when there is none to trust. `row.page_url` is the one such value the
  // drawer renders, on both pages this script serves — `renderContext` sits
  // outside the `IS_ADMIN` branch, so the reporter's own /me/issues gets the
  // link too. The web dialog fills it from `window.location.href`, but
  // it is client-supplied on every write path that reaches it, so a
  // browser-captured value is a convention rather than a constraint.
  //
  // The allowlist is the renderer's `safeUrl`, the same one every link in a
  // comment body goes through, read off `window` at call time for the reason
  // `renderMarkdownInto` does. With issue_markdown.js absent there is no
  // allowlist to consult, so there is no anchor either: the URL renders as
  // the text it is, which is what the comment renderer does with a
  // destination it refuses.
  function safeHref(raw) {
    var md = window.AgnesIssueMarkdown;
    return md && md.safeUrl ? md.safeUrl(raw) : null;
  }

  function badge(text, accent) {
    return el("span", { className: "badge" + (accent ? " badge--" + accent : ""), text: text });
  }

  // Three states, and the middle one is the only one that asks the reader to
  // do something, so it does not hide behind "Open". `awaiting_customer` is
  // written by the support tracker alone and means support has said the ball
  // is the reporter's; the wording turns around with the audience, because on
  // /admin/issues "Waiting for you" would name the wrong person. Anything
  // unrecognised still reads Open: a status this file has not heard of must
  // never render as resolved.
  function statusBadge(status) {
    if (status === "resolved") return badge("Resolved", "success");
    if (status === "awaiting_customer") return badge(IS_ADMIN ? "Waiting on reporter" : "Waiting for you", "info");
    return badge("Open", "warn");
  }

  function getJson(url) {
    return fetch(url, { credentials: "include" }).then(function (r) {
      return r.json().then(
        function (body) {
          return { status: r.status, body: body };
        },
        function () {
          return { status: r.status, body: null };
        }
      );
    });
  }

  function postJson(url, payload) {
    return fetch(url, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    }).then(function (r) {
      return r.json().then(
        function (body) {
          return { status: r.status, body: body };
        },
        function () {
          return { status: r.status, body: null };
        }
      );
    });
  }

  // ── Deep link ─────────────────────────────────────────────────────────
  //
  // One report, reachable by URL. `?report=<ref>` is resolved by the DETAIL
  // endpoint, not by scanning the rendered table: the list is filtered (it
  // opens on "Open" and stops at 200 rows), and the report a notification
  // links to is very often the one that was just resolved — so a row-scan
  // would miss exactly the case the link exists for. `GET /api/issues/{id}`
  // already accepts the `iss_` id or the number interchangeably, so both
  // spellings work with nothing here to tell them apart.
  //
  // The list's own filter is left alone: it is the reader's control, and a
  // link should not silently repoint it.
  var REPORT_PARAM = "report";

  function linkedReport() {
    try {
      var ref = new URL(window.location.href).searchParams.get(REPORT_PARAM);
      return (ref || "").trim() || null;
    } catch (e) {
      // A location we cannot parse must not cost the page its list.
      return null;
    }
  }

  // Keep `?report=` aligned with the OPEN drawer so the address bar is
  // copyable — the same `replaceState` pattern (and the same reason for it)
  // as chat.js::_syncSessionUrl: this page wires no `popstate` handler, so
  // `pushState` would only leave Back walking through every report opened on
  // the way here. Pass a falsy `ref` to clear it, which is what closing does.
  function syncReportUrl(ref) {
    try {
      var u = new URL(window.location.href);
      // Nothing to write when the address bar already says this — which is
      // the common case on a deep-linked load (the param we would set is the
      // one we just read) and on reopening the same row. `replaceState` is
      // main-thread work and browsers rate-limit it, so the comparison is
      // the same one admin_access.js::syncUrl makes.
      if ((u.searchParams.get(REPORT_PARAM) || null) === (ref || null)) return;
      if (ref) u.searchParams.set(REPORT_PARAM, ref);
      else u.searchParams.delete(REPORT_PARAM);
      window.history.replaceState({}, "", u.toString());
    } catch (e) {
      // Best-effort: a URL (or a `history`) that will not round-trip must
      // never break the drawer it was only describing.
    }
  }

  // ── List ──────────────────────────────────────────────────────────────

  //: The rendered fields of the rows last painted. A refresh bringing the
  //: same back only re-reads the relative times, so a selection in the table
  //: survives the tick.
  var listSignature = null;

  // `quiet` is the live refresh: the table stays up while it fetches, and a
  // failed refresh says nothing, because the rows on screen are still the
  // last good answer and a toast every 30 seconds on a flaky connection is
  // noise. It stands down while a loud load's spinner is up: taking a
  // generation would drop that answer, and failing quietly would leave the
  // spinner over nothing.
  function loadList(quiet) {
    var loading = document.getElementById("iss-loading");
    if (quiet && !loading.hidden) return;
    var empty = document.getElementById("iss-empty");
    var wrap = document.getElementById("iss-table-wrap");
    var tbody = document.getElementById("iss-tbody");
    if (!quiet) {
      // The table is about to be hidden, so nothing on screen matches any
      // signature any more. Kept, a failed load followed by a quiet refresh
      // bringing back the same rows took the no-repaint shortcut and left
      // the table hidden (Devin review, #2748).
      listSignature = null;
      loading.hidden = false;
      empty.hidden = true;
      wrap.hidden = true;
    }
    var url = LIST_URL + "?status=" + encodeURIComponent(state.status) + "&limit=200";
    var generation = ++listGeneration;
    getJson(url).then(function (res) {
      if (generation !== listGeneration) return;
      loading.hidden = true;
      if (res.status !== 200) {
        if (quiet) return;
        toast("warn", detailMessage(res.body, "Couldn't load reports."));
        empty.hidden = false;
        return;
      }
      var rows = (res.body && res.body.data) || [];
      var signature = rows.map(rowSignature).join("\n");
      if (quiet && signature === listSignature) {
        refreshTimes(tbody);
        return;
      }
      listSignature = signature;
      // A repaint must not take keyboard focus off the row the reader is on.
      var active = document.activeElement;
      var focusedId = active && active.parentNode === tbody ? active.getAttribute("data-id") : null;
      tbody.textContent = "";
      empty.hidden = rows.length > 0;
      wrap.hidden = !rows.length;
      rows.forEach(function (row) {
        var tr = tbody.appendChild(renderRow(row));
        if (row.id === focusedId) tr.focus();
      });
    }).catch(function () {
      // `getJson` turns a malformed BODY into {status, body: null} but lets a
      // transport failure reject. Without this the spinner outlived the
      // failure and the page stayed blank until a reload (#2402).
      if (generation !== listGeneration || quiet) return;
      loading.hidden = true;
      empty.hidden = false;
      toast("warn", "Couldn't load reports — check your connection.");
    });
  }

  // What `renderRow` paints, and nothing else: a push that only refreshes
  // metadata moves `updated_at` and must not rebuild the table.
  function rowSignature(row) {
    return [
      row.id, issueRef(row), row.title, row.created_by_email || row.created_by, categoryLabel(row),
      row.status, row.external_error, row.last_activity_at, row.created_at,
    ].join("\u0001");
  }

  function refreshTimes(tbody) {
    var cells = tbody.querySelectorAll("td[data-iso]");
    for (var i = 0; i < cells.length; i++) cells[i].textContent = relTime(cells[i].getAttribute("data-iso"));
  }

  function renderRow(row) {
    var tr = el("tr", { attrs: { tabindex: "0", role: "button", "data-id": row.id } });
    tr.appendChild(el("td", { text: issueRef(row) }));
    tr.appendChild(el("td", { className: "iss-title-cell", text: row.title || "" }));
    if (IS_ADMIN) {
      tr.appendChild(el("td", { className: "iss-reporter-cell", text: row.created_by_email || row.created_by || "—" }));
    }
    if (SHOW_CATEGORY) {
      tr.appendChild(el("td", { text: categoryLabel(row), attrs: { "data-field": "category" } }));
    }
    var statusTd = el("td");
    statusTd.appendChild(statusBadge(row.status));
    // "Which reports are parked", answered in the table. `external_error` is
    // the stamp the outbound sender puts on a report it will not retry, and
    // NOTHING clears it on its own — so without a marker here a parked report
    // is indistinguishable from an ordinary open one and the operator has no
    // signal at all. The tracker's own words are the title, so the queue can
    // be scanned without opening every row; the full text is in the drawer.
    // Admin-only for the same reason as the Reporter cell — this is the
    // mirror's plumbing, and `/me/issues` is not where it belongs. Not a
    // boundary: `GET /api/issues/mine` selects `r.*`, so the column is in the
    // reporter's own row either way. Making it one is a server-side
    // projection change, not a render flag.
    if (IS_ADMIN && row.external_error) {
      var parked = badge("Parked", "danger");
      // A string the TRACKER authored — `setAttribute`, never markup.
      parked.setAttribute("title", row.external_error);
      statusTd.appendChild(parked);
    }
    tr.appendChild(statusTd);
    // Updated is `last_activity_at`: a comment and a status move both bump it
    // (issue_reports_pg.py) and the list is ordered on it, while a push that
    // only refreshes metadata leaves it alone. `updated_at` would move on
    // that push too and read as activity nobody can find in the thread.
    tr.appendChild(timeCell(row.last_activity_at || row.created_at, "updated"));
    tr.appendChild(timeCell(row.created_at, "created"));
    tr.addEventListener("click", function () {
      openDetail(row.id);
    });
    tr.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openDetail(row.id);
      }
    });
    return tr;
  }

  // `data-field` rather than a positional index: "mine" and "admin" don't
  // share a column count (the Reporter column only exists in admin mode), so
  // a fixed cell index is exactly the kind of thing that quietly points at
  // the wrong column the next time either table's shape changes. The absolute
  // time rides as the title, because "3d ago" is not something to quote.
  function timeCell(iso, field) {
    return el("td", { text: relTime(iso), attrs: { "data-field": field, "data-iso": iso || "", title: absTime(iso) } });
  }

  // ── Detail drawer ────────────────────────────────────────────────────

  // Everything that is NOT a definite "this report is not yours / not there":
  // a status that establishes nothing (401, 500, 501) and no answer at all.
  // The drawer stays saying so and a link's own `?report=` is left where it
  // is, because reloading it is the reader's move and it may well work. One
  // function so the two cannot drift into describing the same situation
  // differently.
  function indeterminate(detail) {
    document.getElementById("iss-detail-title").textContent = "Couldn't load";
    document.getElementById("iss-detail-sub").textContent = detail;
  }

  function openDetail(id) {
    currentDetailId = id;
    // The previous report's row, until this one answers. Left in place, a
    // live refresh during a slow or failed open merged this report's fields
    // onto that one and painted its comments into that thread.
    currentDetailRow = null;
    // The address bar must never name a DIFFERENT report than the drawer is
    // now about. Writing `id` here instead would advertise something no
    // server has confirmed (that is why the write lives in the success
    // branch), so the stale one is CLEARED rather than replaced: open A, then
    // click B and have B fail to load, and the URL still said A — reloading
    // the page the reader was looking at silently opened something else
    // (Devin Review). A deep link opening the report it already names is
    // unchanged by this, since the param and the id agree.
    if (linkedReport() !== id) syncReportUrl(null);
    var generation = ++detailGeneration;
    var dlg = document.getElementById("iss-detail");
    var loading = document.getElementById("iss-detail-loading");
    var content = document.getElementById("iss-detail-content");
    document.getElementById("iss-detail-title").textContent = "Loading…";
    document.getElementById("iss-detail-sub").textContent = "";
    loading.hidden = false;
    content.hidden = true;
    dlg.hidden = false;
    dlg.classList.add("is-open");
    // The panel ships `aria-hidden="true"` so it is out of the accessibility
    // tree while closed; clearing `hidden` and adding the class does not undo
    // that, so a screen-reader user got a drawer they could see nothing of
    // (#2402).
    dlg.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";

    getJson("/api/issues/" + encodeURIComponent(id)).then(function (res) {
      // Ignore a response that does not belong to the CURRENT opening. Two
      // rows clicked in quick succession start two fetches, and the first to
      // ARRIVE is not necessarily the one asked for last — without this the
      // drawer could show issue A's text while every action on it (comment,
      // resolve) still addressed issue B. Keyed on the opening rather than
      // the id, so closing and reopening the same report does not let the
      // abandoned request through either (#2402).
      if (generation !== detailGeneration) return;
      loading.hidden = true;
      if (res.status === 404) {
        // The one status that settles the question. ONE answer to it too,
        // whichever way the drawer was opened: land on the list, and drop the
        // dead `?report=` so a reload does not retry it. There is nothing on
        // this screen for the reader to act on, and keying this on how they
        // arrived would mean the same id behaves one way clicked and another
        // way reloaded from the address bar.
        //
        // Deliberately the client's own sentence rather than the server's.
        // The 404 quotes the ref back ("No issue 'x' you can see."), and the
        // ref can now come from a link anyone can send — relaying it would
        // render a stranger's text, unbounded, on the reader's screen. It
        // also carries nothing extra: the 404 reads the same for an id that
        // does not exist and one that belongs to someone else (issues.py::
        // _owned_or_admin, ids must not be probeable), which is what stops a
        // link being a way to find out which.
        closeDetail();
        toast("warn", "That report isn't available.");
        return;
      }
      if (res.status !== 200) {
        // Anything else establishes NOTHING about the report — a 401 is an
        // expired session, a 500 is transient, a 501 is the backend. Closing
        // on those would throw away a link that is still good, and a reload
        // could no longer retry it (Devin Review). Same treatment as no
        // answer at all, below: keep the drawer, keep the link, say so.
        indeterminate(detailMessage(res.body, "This report could not be loaded — try again."));
        return;
      }
      content.hidden = false;
      // The address bar names the report only once the server has confirmed
      // it, and names it by the CANONICAL id: `?report=42` is a legal way to
      // ask (the endpoint resolves both), but one report should have one
      // shareable URL, and writing the param up front would advertise a link
      // to a drawer that then failed to load. Same order as chat.js, which
      // writes `?session=` from the conversation rather than from the click.
      syncReportUrl(res.body && res.body.id ? res.body.id : id);
      // Re-pin to the canonical id for the same reason: every write and every
      // live refresh addresses `currentDetailId`, and one report should be
      // fetched under one name. Safe here — the generation guard above has
      // already dropped any response that no longer owns the drawer.
      if (res.body && res.body.id) currentDetailId = res.body.id;
      currentDetailRow = res.body;
      renderDetail(currentDetailRow);
    }).catch(function () {
      // Transport failure: `getJson` rejects rather than returning a status,
      // so without this the drawer sat on "Loading…" for good (#2402).
      if (generation !== detailGeneration) return;
      loading.hidden = true;
      indeterminate("The report could not be fetched — check your connection and try again.");
    });
  }

  function closeDetail() {
    var dlg = document.getElementById("iss-detail");
    dlg.classList.remove("is-open");
    dlg.hidden = true;
    dlg.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
    detailGeneration++;
    currentDetailId = null;
    currentDetailRow = null;
    syncReportUrl(null);
  }

  // Everything above the report body: what a live refresh repaints when the
  // report's own state moves, without touching the body, the thread or the
  // reply box underneath it.
  function renderHeader(row) {
    document.getElementById("iss-detail-title").textContent = issueRef(row) + " " + (row.title || "");
    // The title names the tracker's key once there is one, and `repo.get()`
    // now resolves that key as well as a number and an `iss_…` id — so it IS
    // an identifier a reader can act on. The local number still goes here,
    // for the two cases the key cannot cover: a key that collides with
    // another report's (ambiguous keys resolve to nothing, by design) and one
    // carrying punctuation a URL path segment will not take. The number is
    // the identifier a report has from the moment it is filed and never
    // loses.
    document.getElementById("iss-detail-sub").textContent =
      (row.external_key ? "#" + row.number + " · " : "") +
      "Reported " + relTime(row.created_at) + " · " + row.source_surface + " · last activity " + relTime(row.last_activity_at);

    var badges = document.getElementById("iss-detail-badges");
    badges.textContent = "";
    var category = categoryLabel(row);
    if (category) badges.appendChild(badge(category));
    badges.appendChild(statusBadge(row.status));

    if (IS_ADMIN) {
      var reporter = document.getElementById("iss-detail-reporter");
      reporter.textContent = "Reported by " + (row.created_by_email || row.created_by || "—");
    }
  }

  function renderDetail(row) {
    renderHeader(row);

    // The report body is the reporter's own words in the same thread as their
    // comments, written in the same dialect, so it renders the same way. The
    // line between "support's reply renders and the reporter's does not" and
    // "the reporter's comment renders and their own report does not" is the
    // same drift, drawn one element higher: a reporter types repro steps as a
    // list, sees them raw here, then types a follow-up in the box below and
    // sees THAT rendered. The empty state still works — an empty body appends
    // no nodes, so `.iss-detail-body:empty::before` still fires.
    renderMarkdownInto(document.getElementById("iss-detail-body"), row.body);

    renderContext(row);
    renderScreenshot(row);
    if (IS_ADMIN) {
      renderExternal(row);
      renderResolve(row);
    }
    renderComments(row.comments || []);

    var commentBox = document.getElementById("iss-comment-body");
    setCommentValue("");
    // Only when the drawer has actually moved to another report — see
    // `uploadsReportId`.
    if (uploadsReportId !== row.id) {
      uploadsReportId = row.id;
      clearPendingUploads();
    }
    // The drawer being open is the first moment 490 KB of editor is worth
    // fetching. `mount` is idempotent, never throws at us, and does nothing
    // at all if its bundle cannot be had.
    if (commentBox && window.AgnesIssueEditor) window.AgnesIssueEditor.mount(commentBox);

    rescanTableCues();
  }

  function renderContext(row) {
    var dl = document.getElementById("iss-detail-context");
    dl.textContent = "";
    var ctx = row.context_json || {};

    function pair(label, valueEl) {
      dl.appendChild(el("dt", { text: label }));
      var dd = el("dd");
      dd.appendChild(valueEl);
      dl.appendChild(dd);
    }

    if (row.page_url) {
      var href = safeHref(row.page_url);
      pair(
        "Page",
        href
          ? el("a", { text: row.page_url, attrs: { href: href, target: "_blank", rel: "noopener" } })
          : document.createTextNode(row.page_url)
      );
    }
    if (ctx.app_version) {
      pair("Version", document.createTextNode(ctx.app_version + (ctx.app_commit ? " (" + ctx.app_commit + ")" : "")));
    }
    if (ctx.user_agent) {
      pair("Browser", document.createTextNode(ctx.user_agent));
    }
    if (ctx.viewport) {
      pair("Viewport", document.createTextNode(ctx.viewport));
    }
    if (ctx.chat_session_id) {
      var sessLink = el("a", {
        text: ctx.chat_session_id,
        attrs: { href: "/chat?session=" + encodeURIComponent(ctx.chat_session_id) },
      });
      pair("Chat session", sessLink);
    }
    if (row.resolved_by || row.resolved_at) {
      pair(
        "Resolved",
        document.createTextNode((row.resolved_by || "—") + (row.resolved_at ? " · " + absTime(row.resolved_at) : ""))
      );
    }

    var errorsBox = document.getElementById("iss-detail-errors");
    errorsBox.textContent = "";
    var errors = ctx.recent_errors || [];
    if (errors.length) {
      var list = el("div", { className: "iss-errors-list" });
      errors.forEach(function (e) {
        list.appendChild(el("div", { text: "[" + (e.kind || "error") + "] " + (e.message || "") }));
      });
      errorsBox.appendChild(list);
    }
  }

  function renderScreenshot(row) {
    var wrap = document.getElementById("iss-detail-screenshot-wrap");
    var img = document.getElementById("iss-detail-screenshot");
    if (row.screenshot_path) {
      img.src = "/api/issues/" + encodeURIComponent(row.id) + "/screenshot";
      wrap.hidden = false;
    } else {
      img.removeAttribute("src");
      wrap.hidden = true;
    }
  }

  function renderResolve(row) {
    var banner = document.getElementById("iss-resolved-banner");
    var box = document.getElementById("iss-resolve-box");
    if (row.status === "resolved") {
      banner.textContent =
        "Resolved by " + (row.resolved_by || "—") + (row.resolved_at ? " · " + absTime(row.resolved_at) : "") +
        (row.resolution_note ? " — " + row.resolution_note : "");
      banner.hidden = false;
      box.hidden = true;
    } else if (row.external_key) {
      // A report mirrored to a configured support tracker is resolved THERE:
      // that tracker owns its status and pushes the change back. Offering
      // the box here would promise something the server refuses with a 409,
      // and even if it did not, the next inbound push would flip the report
      // straight back open and strand the note.
      // The second sentence is the recovery, and this banner is the only
      // place a web-only admin can meet it: the resolve box is hidden here,
      // so unlike the CLI and MCP they never see the 409 whose hint names
      // the route. It used to name the CLI command, because the page had no
      // control at all; now it points at the one the External tracker panel
      // offers. No direction word — the panel's position is layout, and this
      // sentence should not have to be re-checked when the drawer is
      // reordered.
      banner.textContent =
        "Tracked as " + row.external_key + " — resolve it in the support tracker and it syncs back here. " +
        "Use the External tracker panel to clear the external link if no tracker holds it any more.";
      banner.hidden = false;
      box.hidden = true;
    } else {
      banner.hidden = true;
      box.hidden = false;
      var note = document.getElementById("iss-resolve-note");
      if (note) note.value = "";
    }
  }

  function renderExternal(row) {
    // The mirror's state for this report, and the one route back. Hidden
    // unless something IS holding it: a tracker key, a permanent send
    // failure, or both. An instance that mirrors nothing never sees it.
    var box = document.getElementById("iss-external");
    var stateEl = document.getElementById("iss-external-state");
    var errBox = document.getElementById("iss-external-error");
    var reason = document.getElementById("iss-external-reason");
    var btn = document.getElementById("iss-external-clear");
    // These controls are ONE set reused for every report, so they are reset
    // BEFORE the early return, not after it: hiding the panel does not empty
    // it, and a reason typed against a parked report was still sitting in the
    // box — with the button still armed — behind the hidden panel of the next
    // report opened. Never defaulted or prefilled either way, because this is
    // the only thing the audit row can say about why the report was released.
    reason.value = "";
    btn.disabled = true;
    var parked = !!row.external_error;
    var linked = !!row.external_key;
    if (!parked && !linked) {
      box.hidden = true;
      return;
    }
    stateEl.textContent = linked
      ? "Tracked as " + row.external_key + ". That tracker owns this report's status."
      : "Never filed. The sender stopped retrying this report, so it is out of the outbound queue " +
        "and nothing will put it back on its own.";
    // The tracker's OWN words, verbatim. A paraphrase is how an operator ends
    // up fixing the wrong thing, and a bare "delivery failed" says nothing
    // they can act on.
    errBox.textContent = row.external_error || "";
    errBox.hidden = !parked;
    // Status-aware, because the consequence genuinely differs. The outbound
    // queue selects `status <> 'resolved'` (`list_pending_reports`), so
    // clearing a RESOLVED report releases it without refiling it — pinned by
    // `test_unlinking_a_resolved_report_does_not_refile_it`. One static
    // sentence promising "the next send attempt can file it again" left an
    // admin waiting for a ticket that is never raised (Devin review, #2642).
    document.getElementById("iss-external-effect").textContent =
      row.status === "resolved"
        ? "Clearing releases this report and its comment thread from the tracker. It stays " +
          "resolved here and is not filed again — the outbound queue skips resolved reports. " +
          "It goes on the audit trail with your reason."
        : "Clearing releases this report and its comment thread from the tracker and returns " +
          "both to the outbound queue, so the next send attempt can file it again. It goes on " +
          "the audit trail with your reason.";
    box.hidden = false;
  }

  function renderComments(comments) {
    var box = document.getElementById("iss-comments");
    box.textContent = "";
    if (!comments.length) {
      box.appendChild(el("p", { className: "iss-comments-empty", text: "No comments yet." }));
      return;
    }
    comments.forEach(function (c) {
      box.appendChild(renderComment(c));
    });
  }

  // The card on screen for comment `id`, or null. Compared by property rather
  // than built into a selector: the id is server-generated, but there is no
  // reason to trust that at the DOM layer.
  function commentCard(id) {
    var cards = document.querySelectorAll("#iss-comments .iss-comment");
    for (var i = 0; i < cards.length; i++) {
      if (cards[i].getAttribute("data-comment-id") === id) return cards[i];
    }
    return null;
  }

  // Put the comments not already on screen into the thread, and record them
  // on `currentDetailRow`. Cards already there are never rebuilt: one may be
  // receiving its uploads, and rebuilding it would orphan them. Returns the
  // last card added, or null when every comment was already shown.
  //
  // **By `created_at`, not arrival.** The server orders the thread by the
  // tracker's timestamp, and a reply the hourly sweep delivers late belongs
  // above whatever the reporter posted in between. Appending it would show
  // one order now and another on reload.
  function appendComments(comments) {
    var box = document.getElementById("iss-comments");
    var known = {};
    ((currentDetailRow && currentDetailRow.comments) || []).forEach(function (c) {
      known[c.id] = true;
    });
    var last = null;
    comments.forEach(function (c) {
      if (known[c.id]) return;
      known[c.id] = true;
      var empty = box.querySelector(".iss-comments-empty");
      if (empty) empty.remove();
      var card = renderComment(c);
      box.insertBefore(card, firstCardAfter(box, c));
      last = card;
      if (currentDetailRow) currentDetailRow.comments = (currentDetailRow.comments || []).concat([c]);
    });
    if (last) rescanTableCues();
    return last;
  }

  // The first card that sorts after `c`, or null for the end of the thread.
  // `(created_at, id)`, the order `list_comments` returns, so two comments
  // stamped the same second land where a reload would put them.
  function firstCardAfter(box, c) {
    var at = Date.parse(c.created_at);
    if (isNaN(at)) return null;
    var cards = box.children;
    for (var i = 0; i < cards.length; i++) {
      var other = Date.parse(cards[i].getAttribute("data-created-at"));
      if (other > at || (other === at && (cards[i].getAttribute("data-comment-id") || "") > (c.id || ""))) {
        return cards[i];
      }
    }
    return null;
  }

  // **One table, read once, for both the badge and the side of the thread.**
  //
  // Three parties share a thread, not two. `reporter` filed the report.
  // `admin` administers THIS instance and, on a customer-run one, is the
  // customer's own staff. `support` answers on the support tracker and is
  // written only by the inbound push. Badging the last two the same put
  // **Admin** over words the reporter's own colleagues did not write, naming
  // a role on an instance that person has no account on.
  //
  // A table rather than conditionals, because the badge, the alignment and
  // the tint are one question asked three times and a fourth kind must not
  // need an edit in three places. The tint is support's alone: it is what
  // tells the desk from this instance's own admin on the same side.
  //
  // **An unknown kind is "Other", on the right.** The page used to read
  // anything that was not `admin` as the reporter, which is the one mistake
  // that must never be made by accident: it renders somebody else's words as
  // though the reporter wrote them, in the reporter's own thread. A neutral
  // label on the answering side claims nothing about who wrote it, and the
  // reporter can always tell their own words from a stranger's.
  var COMMENT_FACETS = {
    reporter: { label: "Reporter", side: "left" },
    admin: { label: "Admin", side: "right" },
    support: { label: "Support", side: "right", tone: "support" },
  };

  var UNKNOWN_FACET = {
    label: "Other",
    side: "right",
  };

  // `hasOwnProperty`, not a bare lookup: `COMMENT_FACETS["constructor"]`
  // answers with an inherited function, which is truthy and has neither a
  // label nor a side. The column cannot hold that today; the guard costs one
  // call and does not depend on it staying true.
  function commentFacet(kind) {
    return Object.prototype.hasOwnProperty.call(COMMENT_FACETS, kind)
      ? COMMENT_FACETS[kind]
      : UNKNOWN_FACET;
  }

  function renderComment(c) {
    var facet = commentFacet(c.author_kind);
    var card = el("div", {
      className: "iss-comment iss-comment--" + facet.side + (facet.tone ? " iss-comment--" + facet.tone : ""),
      // What a live refresh keys on: which comment this is, and where in the
      // thread a late one goes.
      attrs: { "data-comment-id": c.id || "", "data-created-at": c.created_at || "" },
    });
    var meta = el("div", { className: "iss-comment-meta" });
    // `author_display_name` FIRST: a comment synced from an external
    // tracker has no local identity at all, so both fallbacks below are
    // null and the author rendered as "—". It also wins for a local
    // comment that somehow has one, which is the right precedence — a name
    // is what a reader wants, an email is the fallback.
    meta.appendChild(
      el("span", {
        className: "iss-comment-author",
        text: c.author_display_name || c.author_email || c.author_id || "—",
      })
    );
    meta.appendChild(badge(facet.label));
    meta.appendChild(el("span", { text: relTime(c.created_at) }));
    card.appendChild(meta);
    // Deliberately NOT branched on the facet: support's reply and the
    // reporter's own comment are written in the same box, in the same
    // dialect, and must render the same way. The facet decides the badge and
    // which side the card sits on, and nothing about the body.
    var body = el("div", { className: "iss-comment-body iss-md" });
    renderMarkdownInto(body, c.body);
    try {
      markRemovedAttachments(body, c.removed_attachments);
    } catch (e) {
      // The body already rendered; a failure here costs only the placeholder.
    }
    card.appendChild(body);
    var strip = renderUploads(c);
    if (strip) card.appendChild(strip);
    return card;
  }

  // A file support removed, in the slot it used to fill: its name, and who
  // took it away. No link — the route answers 404 for it — and no picture.
  // One node for both directions, so a reporter's own upload and a file
  // support sent read the same way once support has removed them.
  // `createElement` only: the name is a string someone outside this instance
  // chose.
  function removedFileNode(name) {
    var slot = el("span", { className: "iss-file-removed" });
    slot.appendChild(el("span", { className: "iss-file-removed-name", text: name || "attachment" }));
    slot.appendChild(el("span", { className: "iss-file-removed-note", text: "Removed by support" }));
    return slot;
  }

  // The minted inbound-attachment path, capturing the tracker id. The same
  // shape `MINTED_ATTACHMENT_RE` in issue_markdown.js admits, so every URL the
  // renderer will draw is one this can recognise.
  var ATTACHMENT_PATH_RE = /^\/api\/issues\/[A-Za-z0-9_-]{1,128}\/attachments\/([A-Za-z0-9_-]{1,128})$/;

  // **Inbound files support removed, found in the RENDERED body.** A synced
  // comment draws its files from minted URLs in its own text, so the gap is
  // where the renderer put the picture (or, for a non-image, the link). That
  // renderer is issue_markdown.js and stays ignorant of removals: it turns a
  // dialect into nodes and nothing else, and teaching it to consult the
  // thread's state would give the one module that must stay free of
  // `innerHTML` a second job. So this walks what it built instead.
  //
  // An image is replaced WITH ITS WRAPPER, never on its own. The wrapper is
  // what the renderer's error handler rewrites to "(not available)" when
  // the load fails — and a removed file's load does fail — so replacing only
  // the <img> would leave that handler free to overwrite the placeholder.
  // Runs before the card is attached, so nothing has been fetched yet.
  function markRemovedAttachments(body, removed) {
    if (!removed || !removed.length) return;
    // No prototype: a tracker id is data, and `names["constructor"]` is not.
    var names = Object.create(null);
    removed.forEach(function (r) {
      names[r.id] = r.filename;
    });
    (function visit(parent) {
      for (var i = 0; i < parent.childNodes.length; i++) {
        var node = parent.childNodes[i];
        if (node.nodeType !== 1) continue;
        var ref = removedRef(node);
        if (ref !== null && ref in names) {
          parent.replaceChild(removedFileNode(names[ref]), node);
        } else {
          visit(node);
        }
      }
    })(body);
  }

  // Which tracker file this element draws, as its id, or null. A link names
  // it in `href`; a picture is the renderer's wrapper around one <img>.
  function removedRef(node) {
    var url = null;
    if (node.tagName === "A") {
      url = node.getAttribute("href");
    } else if (node.tagName === "SPAN" && node.childNodes.length === 1) {
      var img = node.childNodes[0];
      if (img.nodeType === 1 && img.tagName === "IMG") url = img.getAttribute("src");
    }
    var m = url === null ? null : ATTACHMENT_PATH_RE.exec(url);
    return m ? m[1] : null;
  }

  // The files this comment carries, as a strip under its words.
  //
  // **Built from DATA, never from the body.** The reporter's text is never
  // rewritten, so there is no URL in it to render and `issue_markdown.js`
  // needs no change — which is the whole reason this can be a separate
  // element rather than a dialect. `createElement` throughout, like every
  // other node on this page: the filename is a string a person typed on
  // their own machine, and an `innerHTML` here would be the one place on the
  // thread where that string is markup.
  //
  // An allowlisted image renders as a picture; everything else renders as a
  // download link naming the file. `alt` carries the filename for the same
  // reason the link does — a picture that fails to load must still say what
  // it was.
  function renderUploads(c) {
    var uploads = c && c.uploads;
    if (!uploads || !uploads.length) return null;
    var strip = el("div", { className: "iss-uploads" });
    uploads.forEach(function (u) {
      strip.appendChild(uploadNode(c.issue_id, u));
    });
    return strip;
  }

  // ONE file's node, which is what makes a landed upload an append rather
  // than a repaint. Re-rendering the whole card per file re-ran the markdown
  // tokenizer over the body every time and destroyed every `<img>` already in
  // the strip — at the five-file cap, five parses and ten image
  // re-resolutions (each a conditional GET the serve route authorizes again)
  // to show what one appended node shows.
  function uploadNode(issueId, u) {
    var href = uploadUrl(issueId, u.id);
    var name = u.filename || "attachment";
    if (u.removed) return removedFileNode(name);
    var file = isInlineImage(u.media_type)
      ? el("img", { className: "iss-upload-img", attrs: { src: href, alt: name } })
      : el("a", { className: "iss-upload-link", text: name, attrs: { href: href, download: name } });
    if (!u.deletable) return file;
    var item = el("span", { className: "iss-upload" });
    item.appendChild(file);
    item.appendChild(uploadDeleteButton(issueId, u.id, name, item));
    return item;
  }

  // The uploader's own delete, offered only on a file that has not left this
  // instance (`deletable`, decided by the server for this caller). Once it
  // has, the server answers 409 with a hint to ask support, which is shown as
  // it is and takes the control away: the file is theirs now, not ours.
  function uploadDeleteButton(issueId, uploadId, name, item) {
    var btn = el("button", {
      className: "iss-upload-delete",
      text: "\u00d7",
      attrs: { type: "button", "aria-label": "Delete " + name, title: "Delete this file" },
    });
    function refused(body, status) {
      toast("warn", deleteRefusal(body));
      var sent = status === 409 && body && body.detail && body.detail.error === "already_sent";
      if (sent && btn.parentNode) btn.parentNode.removeChild(btn);
      else btn.disabled = false;
    }
    btn.addEventListener("click", function () {
      var ask = window.confirmModal
        ? window.confirmModal({
            title: "Delete " + name + "?",
            message: "It has not been sent to support yet, so it is removed for good.",
            confirmText: "Delete",
            danger: true,
          })
        : Promise.resolve(window.confirm("Delete " + name + "?"));
      ask.then(function (yes) {
        if (!yes) return;
        btn.disabled = true;
        fetch(uploadUrl(issueId, uploadId), { method: "DELETE", credentials: "include" }).then(
          function (r) {
            if (r.status === 204) {
              if (item.parentNode) item.parentNode.removeChild(item);
              return;
            }
            return r.json().then(
              function (body) {
                refused(body, r.status);
              },
              function () {
                refused(null, r.status);
              }
            );
          },
          function () {
            refused({ detail: "Couldn't delete the file — check your connection." }, 0);
          }
        );
      });
    });
    return btn;
  }

  // A refusal's message AND its hint: for `already_sent` the hint is the
  // whole way forward (ask support), so dropping it would leave only "no".
  function deleteRefusal(body) {
    var detail = body && body.detail;
    var msg = detailMessage(body, "Couldn't delete the file.");
    return detail && typeof detail === "object" && detail.hint ? msg + " " + detail.hint : msg;
  }

  // Put one freshly-uploaded file into a card already on screen, creating the
  // strip if this is the card's first file.
  //
  // Guarded on the card still being in the document: the uploads land after
  // the 201, and by then the reporter may have closed the drawer or opened
  // another report — in which case there is nothing on screen to update, and
  // the next open reads the thread from the server anyway.
  function appendUpload(card, issueId, upload) {
    if (!card || !card.parentNode) return;
    var strip = card.querySelector(".iss-uploads");
    if (!strip) {
      strip = el("div", { className: "iss-uploads" });
      card.appendChild(strip);
    }
    strip.appendChild(uploadNode(issueId, upload));
  }

  // Whether a file is drawn as a picture: in the strip under a sent comment,
  // on the ticket, and so in the preview before it is sent. One test for all
  // three, because a file previewed as a picture and then shown as a link
  // would have the reporter looking at something support never sees.
  function isInlineImage(mediaType) {
    return INLINE_MEDIA_TYPES[String(mediaType || "").toLowerCase()] === 1;
  }

  function uploadUrl(issueId, uploadId) {
    return "/api/issues/" + encodeURIComponent(issueId) + "/uploads/" + encodeURIComponent(uploadId);
  }

  // ── Actions ───────────────────────────────────────────────────────────

  // Apply a newer row of the OPEN report to the drawer: a mutation's answer
  // or a live refresh. Only if it is NOT OLDER than what is already on screen.
  //
  // `detailGeneration` answers "is this still the same report?", and both
  // actions on a parked report share one value of it — by design, they ARE the
  // same opening — so it cannot order two writes to that opening against each
  // other. A parked report (open, stamped, no key) shows Resolve AND Clear at
  // once, each disabling only its own button, so the two can be in flight
  // together; a Clear whose refreshed row was read before a concurrent Resolve
  // committed could then land last and paint the report open again (Devin
  // review, #2642).
  //
  // `updated_at` can order them: every mutating repository method sets it to
  // `current_timestamp`, so whichever write COMMITTED last carries the later
  // stamp — regardless of which request was sent first or which response
  // arrived first, neither of which start-order tracking would get right.
  // Missing on either side, the row is applied: a fence is not worth a blank
  // drawer.
  //
  // **Repainted in place, never through `renderDetail`.** That is for a
  // drawer moving to another report: it empties the reply box and rebuilds
  // every card, which on the same report wiped a reply being typed and
  // orphaned the cards uploads were landing in. Here each part repaints only
  // when the fields it shows moved, and a panel's input clears with it: a
  // resolve moves `status`, so the note box empties, as it should.
  function applyMutationRow(row) {
    var prev = currentDetailRow || {};
    var seen = prev.updated_at;
    if (seen && row && row.updated_at && Date.parse(row.updated_at) < Date.parse(seen)) return false;
    // `row` may be `repo.get()`'s shape (no `comments` key). The thread is
    // what is on screen, and `appendComments` adds what is new to it.
    currentDetailRow = Object.assign({}, prev, row, { comments: prev.comments || [] });
    var next = currentDetailRow;
    appendComments(row.comments || []);
    if (
      prev.updated_at !== next.updated_at ||
      prev.last_activity_at !== next.last_activity_at ||
      prev.status !== next.status
    ) {
      renderHeader(next);
      renderContext(next);
    }
    if (prev.screenshot_path !== next.screenshot_path) renderScreenshot(next);
    if (
      IS_ADMIN &&
      (prev.status !== next.status || prev.external_key !== next.external_key || prev.external_error !== next.external_error)
    ) {
      renderExternal(next);
      renderResolve(next);
    }
    return true;
  }

  // ── Picking files for the next comment ────────────────────────────────
  //
  // **Nothing uploads until the comment exists.** The files are held here,
  // shown as chips, and posted one at a time once the 201 comes back. The
  // alternative — a draft-scoped upload — needs a nullable `comment_id`, a
  // binding step at post time and a collector for files nobody ever posted;
  // this needs none of the three, and it is the flow the report path already
  // runs (`POST /api/issues` then `PUT .../screenshot`).
  //
  // **An entry belongs to a comment the moment that comment exists, and that
  // ownership is the whole state machine.** `commentId` is null while the
  // file is still a draft and set once the 201 that will carry it has come
  // back — after which nothing else may count it, re-send it, or take it.
  // Without that, posting a second comment while the first one's files were
  // still going up uploaded them TWICE, once to each comment, and a file
  // picked during that window was announced to neither (Devin review, #2730).
  // `attachment_count` counts drafts alone, so a late pick is simply the
  // next comment's file rather than a miscount of this one's.
  //
  // The honest cost is stated where the reporter meets it: a failed upload
  // keeps its chip, in an error state, with a Retry that goes back to ITS OWN
  // comment — and the comment is already posted, so nothing they typed is at
  // risk. That is smaller than the alternative, a Post button that takes
  // several seconds and loses the text if the tab closes.
  //
  // Each entry is `{file, reportId, state, error, posting, commentId,
  // issueId, comment, card, controller, cancelled}`. `state` is "queued",
  // "uploading" or "error"; `reportId` is the report it was picked on, which
  // is the only one whose drawer shows its chip; `posting` is set while the
  // comment that will carry it is in flight; `card` is the comment card the
  // file paints itself into, and `controller` is what lets the × stop a
  // request already in the air.
  var pendingUploads = [];

  //: Which report the picked files belong to.
  //:
  //: `renderDetail` repaints for a DIFFERENT report — where the picks must
  //: go, or a file chosen for A is uploaded onto B by someone who never chose
  //: it there — but it is ALSO reached from `applyMutationRow` on the SAME
  //: report, when an admin resolves or unlinks one. Clearing there threw away
  //: files that had just been picked, and took the chips of uploads still in
  //: flight off the screen while the requests carried on.
  var uploadsReportId = null;

  // This report's files that no comment has taken yet: what the next Post
  // announces and sends, and what the per-comment cap is measured against.
  function draftUploads() {
    return pendingUploads.filter(function (entry) {
      return !entry.commentId && !entry.posting && entry.reportId === uploadsReportId;
    });
  }

  // The drawer moved to another report: drop the files that were picked and
  // never posted. A file whose comment is in flight, or already exists, still
  // has somewhere to go. It stays, off screen, and its chip, Retry included,
  // comes back when its own report is opened again; dropping it left a
  // failed upload with no way to retry it.
  function clearPendingUploads() {
    pendingUploads = pendingUploads.filter(function (entry) {
      var owned = entry.posting || entry.commentId;
      if (!owned) releasePreview(entry);
      return owned;
    });
    var input = document.getElementById("iss-attach-input");
    // The input keeps its own FileList, and a picker that still holds
    // yesterday's file re-adds it the moment the same file is chosen again
    // (a `change` event does not fire for an identical selection).
    if (input) input.value = "";
    renderChips();
  }

  function addPendingFiles(files) {
    if (!files || !files.length) return;
    var refused = [];
    for (var i = 0; i < files.length; i++) {
      var file = files[i];
      // Against the DRAFTS, not the whole list: a chip still going up (or
      // stuck in an error state) belongs to a comment that is already posted
      // and has nothing to do with how many files the next one may carry.
      if (draftUploads().length >= MAX_UPLOADS) {
        refused.push("only " + MAX_UPLOADS + " files fit on one comment");
        break;
      }
      // The route refuses an empty body, and here that would be a comment
      // posted for a file that can never land.
      if (!file.size) {
        refused.push('"' + file.name + '" is empty');
        continue;
      }
      if (file.size > MAX_UPLOAD_BYTES) {
        // The number is not in the message on purpose: it is a transport
        // detail nobody can act on, and the thing they CAN do is email it.
        refused.push('"' + file.name + '" is too large — email it to support instead');
        continue;
      }
      pendingUploads.push({ file: file, reportId: uploadsReportId, state: "queued", error: "", commentId: null });
    }
    renderChips();
    if (refused.length) toast("warn", refused[0]);
  }

  /** Take an entry out of the list. The quiet half of removing one. */
  function dropPendingUpload(entry) {
    var at = pendingUploads.indexOf(entry);
    if (at >= 0) pendingUploads.splice(at, 1);
    releasePreview(entry);
  }

  // The picture of a file that has not been sent yet, made once per entry
  // from the file itself: a `blob:` URL on this page's own origin, so drawing
  // it sends nothing anywhere. The same class as the sent strip's picture, so
  // the two cannot come to look different. Kept on the entry, because
  // `renderChips` repaints on every state change and a new element per repaint
  // would decode each screenshot again. Null when the browser cannot make a
  // URL, and then the chip names the file, as every chip did before previews.
  function previewImage(entry) {
    if (entry.preview === undefined) {
      entry.preview = null;
      try {
        var src = window.URL.createObjectURL(entry.file);
        entry.preview = { src: src, img: el("img", { className: "iss-upload-img", attrs: { src: src, alt: entry.file.name } }) };
      } catch (e) {
        // No preview; the name still says what is attached.
      }
    }
    return entry.preview && entry.preview.img;
  }

  // Let go of the picture when its entry leaves the list. A `blob:` URL keeps
  // the whole file in memory until it is revoked.
  function releasePreview(entry) {
    if (!entry.preview) return;
    window.URL.revokeObjectURL(entry.preview.src);
    entry.preview = null;
  }

  // What the × does: drop the entry AND stop it if it is already in the air.
  //
  // The abort is the load-bearing half. Splicing alone removed the chip and
  // left the request running, so a file the reporter had just declined landed
  // on the comment and appeared in the strip a moment later.
  function cancelPendingUpload(entry) {
    entry.cancelled = true;
    if (entry.controller) {
      try {
        entry.controller.abort();
      } catch (e) {
        // An abort that throws is not a reason to leave the chip on screen.
      }
    }
    dropPendingUpload(entry);
  }

  // One chip per picked file. Built with `createElement` like everything else
  // here: the name came off a person's own filesystem.
  function renderChips() {
    var box = document.getElementById("iss-attach-chips");
    if (!box) return;
    box.textContent = "";
    pendingUploads.forEach(function (entry) {
      if (entry.reportId === uploadsReportId) box.appendChild(chipNode(entry));
    });
  }

  // A picked file as it will look once sent: a picture when it will be drawn
  // as one, otherwise a chip naming it. Then its state, and the controls that
  // state earns.
  //
  // It sits UNDER the words, where the sent comment's strip and the ticket
  // both put a comment's files, never as a placeholder written into the text:
  // the words are sent as typed and the files always follow, so a marker in
  // the text would show a position the file cannot take, and would reach
  // support as literal text.
  function chipNode(entry) {
    var picture = isInlineImage(entry.file.type) ? previewImage(entry) : null;
    var chip = el("div", {
      className: "iss-chip" + (picture ? " iss-chip--image" : "") + (entry.state === "error" ? " iss-chip--error" : ""),
    });
    if (picture) chip.appendChild(picture);
    var bar = picture ? chip.appendChild(el("div", { className: "iss-chip-bar" })) : chip;
    bar.appendChild(el("span", { className: "iss-chip-name", text: entry.file.name }));
    if (entry.state === "uploading") {
      bar.appendChild(el("span", { text: "uploading…" }));
    } else if (entry.state === "error") {
      bar.appendChild(el("span", { text: entry.error || "upload failed" }));
      // Only an entry that already OWNS a comment can be retried, and the
      // retry goes back to that comment. Posting again would file the file
      // under a different comment than the words it was picked for.
      if (entry.commentId) {
        var retry = el("button", {
          className: "iss-chip-retry",
          text: "Retry",
          attrs: { type: "button", "aria-label": "Retry " + entry.file.name },
        });
        retry.addEventListener("click", function () {
          uploadBatch([entry]);
        });
        bar.appendChild(retry);
      }
    }
    // No × while the comment that will carry the file is being posted. The
    // comment is already on its way and has announced the file, so removing
    // it then left a reply naming a file that never came, which for a reply
    // with no text is an empty one. If the post is refused the × comes back;
    // once it succeeds the file is the comment's, and is removed from there.
    if (entry.posting) {
      bar.appendChild(el("span", { text: "sending…" }));
      return chip;
    }
    var drop = el("button", {
      className: "iss-chip-drop",
      text: "×",
      attrs: { type: "button", "aria-label": "Remove " + entry.file.name },
    });
    drop.addEventListener("click", function () {
      cancelPendingUpload(entry);
      renderChips();
    });
    bar.appendChild(drop);
    return chip;
  }

  // POST one file. The body is the file itself and the metadata rides the
  // query string, which is the shape the route requires — see its docstring
  // for why that, and not a multipart form, is what makes a CSRF token
  // unnecessary.
  function uploadOne(entry) {
    var url =
      "/api/issues/" +
      encodeURIComponent(entry.issueId) +
      "/comments/" +
      encodeURIComponent(entry.commentId) +
      "/uploads?filename=" +
      encodeURIComponent(entry.file.name) +
      "&media_type=" +
      encodeURIComponent(entry.file.type || "");
    return fetch(url, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": UPLOAD_CONTENT_TYPE },
      body: entry.file,
      signal: entry.controller ? entry.controller.signal : undefined,
    }).then(function (r) {
      return r.json().then(
        function (body) {
          return { status: r.status, body: body };
        },
        function () {
          return { status: r.status, body: null };
        }
      );
    });
  }

  // Bind a batch of drafts to the comment that will carry them, which is what
  // stops a second Post from counting or re-sending them: from here on
  // `draftUploads()` does not see these entries.
  function claimUploads(entries, issueId, comment, card) {
    entries.forEach(function (entry) {
      entry.issueId = issueId;
      entry.commentId = comment.id;
      entry.comment = comment;
      entry.card = card;
    });
    comment.uploads = comment.uploads || [];
    return entries;
  }

  // Upload a batch, one at a time, putting each file into its comment as it
  // lands.
  //
  // **Sequential, not parallel**, and that is the request cap rather than
  // politeness: five files at three megabytes each opened at once is fifteen
  // megabytes in flight from a laptop that may be on hotel wifi, and the
  // first failure would be indistinguishable from the fourth.
  //
  // The card is APPENDED to, never re-rendered: the strip is the only part of
  // it that grew, and re-rendering re-ran the markdown tokenizer over the body
  // and recreated every image already on screen, once per landed file.
  function uploadBatch(entries) {
    function step(i) {
      if (i >= entries.length) {
        renderChips();
        return;
      }
      var entry = entries[i];
      // Dropped while it was waiting its turn — the reporter changed their
      // mind, and a queued entry is the easy case: nothing has been sent.
      if (entry.cancelled) return step(i + 1);
      entry.state = "uploading";
      entry.error = "";
      // A real abort, not a flag the response handler checks afterwards: the
      // × on an uploading chip has to stop the file reaching the comment, and
      // without this it only stopped the chip being drawn while the request
      // finished and the file landed anyway.
      entry.controller = typeof AbortController === "function" ? new AbortController() : null;
      renderChips();
      return uploadOne(entry)
        .then(function (res) {
          if (entry.cancelled) return step(i + 1);
          if (res.status === 201 && res.body) {
            entry.comment.uploads.push(res.body);
            appendUpload(entry.card, entry.issueId, res.body);
            dropPendingUpload(entry);
          } else {
            entry.state = "error";
            entry.error = detailMessage(res.body, "upload failed");
          }
          return step(i + 1);
        })
        .catch(function () {
          if (entry.cancelled) return step(i + 1);
          entry.state = "error";
          entry.error = "upload failed";
          return step(i + 1);
        });
    }

    return step(0);
  }

  function submitComment() {
    if (!currentDetailId) return;
    // Pin the report AND the opening: the callback below touches the live
    // drawer, so a response arriving after the user switched reports would
    // otherwise append A's comment into B's thread and bump B's reply count
    // (#2402). The server stored it correctly either way — this is the view.
    var issueId = currentDetailId;
    var generation = detailGeneration;
    var box = document.getElementById("iss-comment-body");
    var body = (commentValue(box) || "").trim();
    // The files THIS comment will carry, pinned before the request goes out.
    //
    // Drafts only, never `pendingUploads.length`: a chip left over from an
    // earlier comment's failed upload is not this comment's file, and
    // counting it both over-promises the send (which then waits for a file
    // that will never arrive under this id) and can push the number past the
    // server's `le=5`, which refuses the whole comment with a 422 —
    // a reporter unable to post at all until they clear stale chips by hand.
    var drafts = draftUploads();
    // A file on its own is a message: a reply that is only a PDF. What is
    // refused is a Post with neither, and the server refuses it too.
    if (!body && !drafts.length) {
      focusCommentBox();
      return;
    }
    var btn = document.getElementById("iss-comment-submit");
    btn.disabled = true;
    // Held while the request is out, so a report switch meanwhile keeps them
    // (see `clearPendingUploads`). Released on any answer: a 201 hands them to
    // the comment, a refusal makes them drafts of their report again.
    function settle() {
      drafts.forEach(function (entry) {
        entry.posting = false;
      });
      renderChips();
    }
    drafts.forEach(function (entry) {
      entry.posting = true;
    });
    renderChips();
    // `attachment_count` is what stops the sender mirroring this comment
    // before its files exist. The server holds the send for it (bounded), so
    // a number that over-promises costs support a short delay and a number
    // that under-promises costs the ticket a picture.
    postJson("/api/issues/" + encodeURIComponent(issueId) + "/comments", {
      body: body,
      attachment_count: drafts.length,
    })
      .then(function (res) {
        settle();
        // Re-enable FIRST, then decide whether this response still owns the
        // drawer. The button is shared by every report, so returning at the
        // guard without restoring it left the next opening with a dead
        // Comment button until a reload (#2402).
        btn.disabled = false;
        if (generation !== detailGeneration) {
          // The drawer is only the VIEW, so only the view waits on it. The
          // comment is stored and has announced its files, and a reply that
          // is only a file is nothing without them: returning here when the
          // reporter had moved on to another report left an empty comment on
          // the server and its file never sent. `drafts` still holds the
          // entries whatever the new drawer did, each carrying its own report
          // and comment ids; with no card on screen, the next open of that
          // report reads the files from the thread.
          if (res.status === 201 && drafts.length) uploadBatch(claimUploads(drafts, issueId, res.body, null));
          return;
        }
        if (res.status !== 201) {
          toast("warn", detailMessage(res.body, "Couldn't post the comment."));
          return;
        }
        setCommentValue("");
        // A live refresh can land between the commit and this 201 and put the
        // comment on screen first. That card is the one the files go into.
        var card = appendComments([res.body]) || commentCard(res.body.id);
        // The list's Updated cell moved with this comment.
        loadList(true);
        // The files go up AFTER the comment exists, one at a time, each
        // putting itself into the card as it lands. Not awaited: the comment
        // is stored and on screen, and holding the box disabled through five
        // uploads would make posting feel like it failed.
        //
        // `claimUploads` first, which is what binds these entries to THIS
        // comment — from that moment a second Post neither counts them nor
        // sends them again.
        if (drafts.length) uploadBatch(claimUploads(drafts, issueId, res.body, card));
      })
      .catch(function () {
        settle();
        btn.disabled = false;
        if (generation !== detailGeneration) return;
        toast("warn", "Couldn't post the comment.");
      });
  }

  function submitResolve() {
    if (!currentDetailId || !IS_ADMIN) return;
    // Pinned for the same reason as submitComment: the callback re-renders
    // the live drawer, so a response landing after the admin moved on would
    // stamp A's resolved state onto B's panel (#2402).
    var issueId = currentDetailId;
    var generation = detailGeneration;
    var note = document.getElementById("iss-resolve-note");
    var btn = document.getElementById("iss-resolve-btn");
    btn.disabled = true;
    postJson("/api/admin/issues/" + encodeURIComponent(issueId) + "/resolve", {
      resolution_note: (note.value || "").trim() || null,
    })
      .then(function (res) {
        // Shared button: restore it before any early return, or the next
        // report opens with Resolve dead (#2402).
        btn.disabled = false;
        if (generation !== detailGeneration) {
          // The drawer moved on. The resolve DID happen, so refresh the list
          // to reflect it — just do not touch the panel now showing another
          // report.
          loadList();
          return;
        }
        if (res.status !== 200) {
          // The 409 body carries the useful, specific sentence ("#42 was
          // already resolved by X at T") — surface it verbatim rather than
          // a generic failure, per the design spec.
          toast("warn", detailMessage(res.body, "Couldn't resolve this report."));
          return;
        }
        applyMutationRow(res.body);
        loadList();
        toast("ok", "Resolved #" + res.body.number + ".");
      })
      .catch(function () {
        btn.disabled = false;
        if (generation !== detailGeneration) return;
        toast("warn", "Couldn't resolve this report.");
      });
  }

  function submitClearExternal() {
    if (!currentDetailId || !IS_ADMIN) return;
    // Pinned like submitComment/submitResolve: the callback re-renders the
    // live drawer, so a response landing after the admin moved on would stamp
    // this report's released state onto another's panel (#2402).
    var issueId = currentDetailId;
    var generation = detailGeneration;
    var reasonBox = document.getElementById("iss-external-reason");
    var btn = document.getElementById("iss-external-clear");
    var reason = (reasonBox.value || "").trim();
    // The third of four guards on "no reason, no clear": the button ships
    // disabled, typing enables it, this survives someone re-enabling it from
    // a console, and the server answers 400 missing_reason regardless.
    if (!reason) {
      reasonBox.focus();
      return;
    }
    btn.disabled = true;
    postJson("/api/admin/issues/" + encodeURIComponent(issueId) + "/unlink-external", { reason: reason })
      .then(function (res) {
        // Shared button, restored before any early return, or the next report
        // opens with Clear dead (#2402) — but restored to what the REASON BOX
        // now says, not to enabled. `renderExternal` empties that box when
        // another report is opened, so an unconditional re-enable here would
        // hand the next report an armed Clear button over a blank reason,
        // which is the one thing this control is built not to offer.
        btn.disabled = !reasonBox.value.trim();
        if (generation !== detailGeneration) {
          // The drawer moved on. The clear DID happen, so refresh the list —
          // just do not touch the panel now showing another report.
          loadList();
          return;
        }
        if (res.status !== 200) {
          // A 409 says whether there was anything to clear, and its hint
          // names what to do instead — surface it verbatim.
          toast("warn", detailMessage(res.body, "Couldn't clear the external link."));
          return;
        }
        applyMutationRow(res.body);
        loadList();
        var freed = res.body.cleared_external_key;
        toast(
          "ok",
          freed
            ? "Released #" + res.body.number + " from " + freed + "."
            : "Cleared the send failure on #" + res.body.number + "."
        );
      })
      .catch(function () {
        btn.disabled = !reasonBox.value.trim();
        if (generation !== detailGeneration) return;
        toast("warn", "Couldn't clear the external link.");
      });
  }

  // ── Live refresh ──────────────────────────────────────────────────────
  //
  // Support's replies and status moves arrive by the inbound push, straight to
  // the database, and nothing told an open page. Polling while the tab is
  // visible is the whole mechanism: the drawer every 10 seconds, the list
  // every third tick. Two refreshes in the air at once are harmless, since
  // the opening check, the `updated_at` fence and the comment ids each drop
  // what is stale or already shown.
  var REFRESH_MS = 10000;
  var LIST_EVERY = 3;
  var refreshTicks = 0;

  function refreshDetail() {
    if (!currentDetailId || !currentDetailRow) return;
    // Pinned like every drawer action, for the same reason (#2402).
    var id = currentDetailId;
    var opening = detailGeneration;
    getJson("/api/issues/" + encodeURIComponent(id))
      .then(function (res) {
        if (opening !== detailGeneration || res.status !== 200 || !res.body) return;
        applyMutationRow(res.body);
      })
      .catch(function () {
        // Quiet: the drawer still shows the last good answer.
      });
  }

  function refresh(withList) {
    if (document.hidden) return;
    refreshDetail();
    if (withList) loadList(true);
  }

  setInterval(function () {
    refresh(++refreshTicks % LIST_EVERY === 0);
  }, REFRESH_MS);
  // Back on the tab is when a reader expects the page to have caught up.
  document.addEventListener("visibilitychange", function () {
    refresh(true);
  });

  // ── Wiring ────────────────────────────────────────────────────────────

  var seg = document.getElementById("iss-status-filter");
  if (seg) {
    seg.addEventListener("click", function (e) {
      var btn = e.target.closest("[data-status]");
      if (!btn) return;
      seg.querySelectorAll(".fbar-seg__btn").forEach(function (b) {
        b.classList.remove("is-active");
        b.setAttribute("aria-selected", "false");
      });
      btn.classList.add("is-active");
      btn.setAttribute("aria-selected", "true");
      state.status = btn.getAttribute("data-status");
      loadList();
    });
  }

  var newReportBtn = document.getElementById("iss-new-report");
  if (newReportBtn) {
    newReportBtn.addEventListener("click", function () {
      if (window.AgnesIssueReport) window.AgnesIssueReport.open();
    });
  }

  var detailDlg = document.getElementById("iss-detail");
  if (detailDlg) {
    detailDlg.addEventListener("click", function (e) {
      if (e.target.closest("[data-iss-close]")) closeDetail();
    });
  }
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && currentDetailId) {
      e.stopPropagation();
      closeDetail();
    }
  });

  var commentSubmitBtn = document.getElementById("iss-comment-submit");
  if (commentSubmitBtn) commentSubmitBtn.addEventListener("click", submitComment);

  // ── Three ways to attach a file, one handler, on the CONTAINER ────────
  //
  // Not on the editor and not on the textarea. `issue_editor.js` mounts
  // CodeMirror NEXT TO the textarea and hides it, so a listener on either
  // one is correct in only one of the two states. A capture-phase listener
  // on `.iss-reply`, which wraps both, fires in both — so the degraded path
  // is not a second code path anyone can forget, and this file touches
  // neither `issue_editor.js` nor `issue_markdown.js`.
  //
  // MEASURED, not assumed (Chromium, the real page, a real Cmd+V): with the
  // editor mounted the paste arrives on `.cm-line` with the file on
  // `clipboardData.files`, and the same listener sees the same shape on the
  // plain textarea when the bundle is blocked. See
  // tests/test_issue_comment_uploads_js.py.
  var replyBox = document.querySelector(".iss-reply");
  var attachInput = document.getElementById("iss-attach-input");
  if (attachInput) {
    attachInput.addEventListener("change", function () {
      addPendingFiles(attachInput.files);
      // Cleared so choosing the SAME file again still fires `change`.
      attachInput.value = "";
    });
  }
  if (replyBox) {
    // **`preventDefault` only when a file is actually there**, and getting
    // this backwards breaks ordinary text pasting, which is the commonest
    // thing anybody does in that box. A paste carrying no file is untouched
    // and reaches CodeMirror's own `text/plain` read exactly as before.
    //
    // `clipboardData.files` and nothing else: never `getData("text/html")`,
    // never `getData` at all. A screenshot on the clipboard is a File blob,
    // not markup, so reading it costs none of what the editor's header
    // argues against.
    replyBox.addEventListener(
      "paste",
      function (e) {
        var data = e.clipboardData;
        if (!data || !data.files || !data.files.length) return;
        e.preventDefault();
        addPendingFiles(data.files);
      },
      true
    );
    replyBox.addEventListener("dragover", function (e) {
      if (!e.dataTransfer) return;
      // Without this the browser NAVIGATES to the dropped file, which loses
      // whatever the reporter had typed.
      e.preventDefault();
      replyBox.classList.add("is-dropping");
    });
    replyBox.addEventListener("dragleave", function () {
      replyBox.classList.remove("is-dropping");
    });
    replyBox.addEventListener("drop", function (e) {
      replyBox.classList.remove("is-dropping");
      if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
      e.preventDefault();
      addPendingFiles(e.dataTransfer.files);
    });
  }
  var resolveBtn = document.getElementById("iss-resolve-btn");
  if (resolveBtn) resolveBtn.addEventListener("click", submitResolve);

  // Typing a reason is what arms the clear. The button ships disabled in the
  // markup, so an admin who never types one never has a control to click.
  var reasonInput = document.getElementById("iss-external-reason");
  var clearBtn = document.getElementById("iss-external-clear");
  if (reasonInput && clearBtn) {
    reasonInput.addEventListener("input", function () {
      clearBtn.disabled = !reasonInput.value.trim();
    });
    clearBtn.addEventListener("click", submitClearExternal);
  }

  loadList();

  // Independent of the list on purpose: the drawer's own fetch is what
  // decides whether the report is reachable, so the link opens at the same
  // speed whether or not the table has painted.
  var linked = linkedReport();
  if (linked) openDetail(linked);
})();
