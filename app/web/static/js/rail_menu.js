/* =====================================================================
 * rail_menu.js — the rail's two menus and its collapsed chat flyout.
 *
 * Three surfaces, one behaviour, hence one module:
 *
 *   #railHelpMenu   the Help row in the foot, above the account (role=menu)
 *   #userMenu       the account row above it                    (role=menu)
 *   #nav-chats      the collapsed strip's door to the chat list (popover)
 *
 * WHAT THIS FIXES, beyond wiring the new `?` menu: the account menu has
 * claimed `role="menu"` with `role="menuitem"` children since it was written,
 * and app.js's `wireDropdown` gave it open/close, outside-click and Escape and
 * nothing else — no focus into the panel, no arrow keys, no trap. To a screen
 * reader that markup promises a menu widget and then behaves like a div of
 * links, which is worse than never having claimed it. Both menus are wired
 * here instead, so the promise and the behaviour are the same object. app.js
 * still calls `wireDropdown("userMenuTrigger", "userMenuPanel")`; the TEMPLATE
 * marks the wrapper `data-rail-menu-wired` and `wireDropdown` stands down when
 * it sees the flag. The flag is authored in the markup rather than stamped
 * here on purpose: app.js's script tag precedes this one, so both being
 * `defer`red means app.js's init runs first and a flag set from this module
 * would arrive after the binding it is meant to prevent — leaving two handlers
 * on one trigger, toggling the panel open and shut in a single click.
 *
 * THE CHAT FLYOUT is the same open/close machinery over different content, and
 * it is deliberately NOT a `role="menu"`: its rows are conversation links with
 * their own per-row "⋮" menus, so it is a panel you Tab through, not a widget
 * you arrow through. Trying to impose roving focus on it would have broken the
 * row menus, which do their own arrow handling (components/chat_row_menu.js).
 *
 * It also does not RENDER anything. The panel is the conversation region the
 * rail already builds — `#rail-history-panel`, flown out of the 56px strip by a
 * class (rail.css). Two renderers already fill that region (chat.js on /chat,
 * rail_history.js everywhere else); a flyout with its own copy of the list
 * would have been a third, drifting from both.
 * ===================================================================== */
(function () {
  "use strict";

  /* Every open surface on the rail, so opening one closes the others. A menu
   * that leaves its neighbour open is two menus over one 240px column. */
  var openSurfaces = [];

  /* Is any surface other than `except` still open? The flag above is on the
   * RAIL, shared by every surface, so it can only come off when the last one
   * closes — otherwise closing a menu while another is open would lift the
   * suppression the other one still needs. */
  function anyOpen(except) {
    return openSurfaces.some(function (s) { return s !== except && s.isOpen(); });
  }

  function closeOthers(except) {
    openSurfaces.slice().forEach(function (s) {
      if (s !== except && s.isOpen()) s.close(false);
    });
  }

  function visible(el) {
    if (el.hasAttribute("hidden") || el.disabled) return false;
    // offsetParent is null for anything `display: none` — which is how the
    // "Show setup checklist" entry hides until there is something to show.
    return el.offsetParent !== null || el === document.activeElement;
  }

  /* Two lists, because a panel is not only its menu items.
   *
   * `itemsIn` — what the ARROW KEYS walk: `[role="menuitem"]` and nothing else.
   * It used to be every focusable descendant, which swept up the account menu's
   * THEME SWITCHER: three radios that are a radiogroup with its own arrow-key
   * semantics, suddenly walked as if they were three more menu items, with
   * their native selection preventDefault'd away. A control that is IN a panel
   * is not automatically an item OF it.
   *
   * `focusablesIn` — what the TAB CYCLE runs over: everything reachable,
   * theme switcher included. Restricting Tab to menu items would have made the
   * one control in these panels that is not a menu item unreachable by
   * keyboard, which is the opposite of the problem being solved.
   *
   * Both are queried per open rather than cached: these panels render
   * conditionally (an item can be absent for a whole class of caller) and the
   * setup-chain entry is revealed by CSS after the fact, so either list is only
   * knowable at the moment it is shown. */
  function itemsIn(panel) {
    return Array.prototype.filter.call(panel.querySelectorAll('[role="menuitem"]'), visible);
  }

  function focusablesIn(panel) {
    var sel = '[role="menuitem"], a[href], button:not([disabled]), input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])';
    return Array.prototype.filter.call(panel.querySelectorAll(sel), visible);
  }

  /* ── The shared open/close core ──────────────────────────────────────────
   * `roving` true  -> a menu widget: focus moves into it, arrows walk it, Tab
   *                   is trapped inside it (ARIA's menu pattern: one tab stop).
   * `roving` false -> a panel: it opens, Escape and outside-click close it,
   *                   and Tab moves through its contents normally.
   */
  function wire(opts) {
    var root = opts.root;
    var trigger = opts.trigger;
    var panel = opts.panel;
    if (!root || !trigger || !panel) return null;

    var surface = {
      isOpen: function () {
        return trigger.getAttribute("aria-expanded") === "true";
      },
      open: function () { setOpen(true, true); },
      close: function (restoreFocus) { setOpen(false, restoreFocus !== false); },
    };

    function setOpen(open, restoreFocus) {
      if (open === surface.isOpen()) return;
      if (open) closeOthers(surface);
      // While ANY rail surface is open, nothing behind it may open itself.
      // rail.css gates the onboarding card's CSS `:hover` reveal on this: that
      // card sits one row above the Help menu, so the open panel is painted
      // over it, and hover does not care what is on top — moving the pointer
      // into the menu opened the popover underneath and painted it across what
      // the caller was reading.
      var rail = root.closest && root.closest("nav.rail");
      if (rail) rail.classList.toggle("rail-menu-open", open || anyOpen(surface));
      trigger.setAttribute("aria-expanded", open ? "true" : "false");
      root.classList.toggle("is-open", open);
      if (typeof opts.onToggle === "function") opts.onToggle(open);
      if (open) {
        if (opts.usesHidden !== false) panel.removeAttribute("hidden");
        if (typeof opts.onOpen === "function") opts.onOpen();
        if (opts.roving) {
          var first = itemsIn(panel)[0];
          if (first) first.focus();
        }
      } else {
        if (opts.usesHidden !== false) panel.setAttribute("hidden", "");
        // Only pull focus back when the close was a deliberate dismissal
        // (Escape, a second click on the trigger). An outside click has already
        // put focus where the user aimed it, and a route change is leaving the
        // page — stealing focus in either case is the bug app.js's own Escape
        // handler was narrowed to avoid.
        if (restoreFocus && trigger.isConnected) trigger.focus();
        if (typeof surface.onClosed === "function") surface.onClosed();
      }
    }

    trigger.addEventListener("click", function (e) {
      // A modified click on a link trigger is the caller asking for a new tab
      // or window — never intercept it. This lives here rather than in a
      // per-surface `shouldIntercept` because it is true of every link trigger,
      // and because a comment in this file once claimed the check was over
      // there when it was nowhere: Cmd/Ctrl-click on the collapsed Chats row
      // was silently swallowed while the changelog advertised that it worked.
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) {
        if (trigger.tagName === "A" && trigger.getAttribute("href")) return;
      }
      if (typeof opts.shouldIntercept === "function" && !opts.shouldIntercept()) return;
      // preventDefault matters for #nav-chats, which is a real <a href>: while
      // the rail is collapsed the click opens the flyout instead of navigating.
      e.preventDefault();
      e.stopPropagation();
      setOpen(!surface.isOpen(), true);
    });

    // Middle-click opens the href in a new tab without firing `click` at all;
    // close whatever is open so the menu is not left standing over the page
    // the caller has just backgrounded a copy of.
    trigger.addEventListener("auxclick", function () { setOpen(false, false); });

    document.addEventListener("click", function (e) {
      if (!surface.isOpen()) return;
      if (root.contains(e.target)) {
        // Activating a menu ITEM dismisses the menu — a link because the page
        // is about to be replaced (and, on a same-document hash link, because
        // the menu would otherwise sit over the target), a button because it
        // has just done its thing. Element kind is deliberately not part of
        // this test: when it was, the `?` menu's <button> rows left it standing
        // open behind the dialog they had just opened, and issue_report.js had
        // to reach in and strip the open class itself.
        //
        // Scoped to `[role=menuitem]`, so a control that is IN a panel without
        // being an item of it — the account menu's theme switcher, three
        // buttons you may want to try in turn — does not close the menu under
        // the hand using it.
        var item = e.target.closest && e.target.closest('[role="menuitem"]');
        if (item && panel.contains(item)) setOpen(false, false);
        return;
      }
      setOpen(false, false);
    });

    panel.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        // Only when this surface is actually open. The chat flyout's panel is
        // `#rail-history-panel` — the ordinary conversation region on every rail
        // page at every width — so an unconditional `stopPropagation()` here ate
        // EVERY Escape pressed with focus inside the chat list, before it could
        // reach the document-level handlers in app.js and
        // components/chat_row_menu.js. `setOpen` already early-returns on "same
        // state"; it is the stop that has to be conditional, not the close.
        if (!surface.isOpen()) return;
        e.stopPropagation();
        setOpen(false, true);
        return;
      }
      if (!opts.roving) return;

      var items = itemsIn(panel);
      if (!items.length) return;
      var at = items.indexOf(document.activeElement);

      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        var step = e.key === "ArrowDown" ? 1 : -1;
        var next = at === -1 ? (step === 1 ? 0 : items.length - 1)
                             : (at + step + items.length) % items.length;
        items[next].focus();
        return;
      }
      if (e.key === "Home" || e.key === "End") {
        e.preventDefault();
        (e.key === "Home" ? items[0] : items[items.length - 1]).focus();
        return;
      }
      // Tab is trapped: Tab out of the last item would otherwise land on the
      // page behind an open menu. Wrapped rather than closed-on-Tab, so the
      // trap is escapable the way the pattern says — Escape.
      //
      // Over `focusablesIn`, NOT `items`: the account panel's theme switcher is
      // not a menu item (see the note there) and trapping Tab to menu items
      // alone would have put it out of reach of the keyboard entirely.
      if (e.key === "Tab") {
        var tabbable = focusablesIn(panel);
        if (!tabbable.length) return;
        e.preventDefault();
        var d = e.shiftKey ? -1 : 1;
        var from = tabbable.indexOf(document.activeElement);
        var to = from === -1 ? 0 : (from + d + tabbable.length) % tabbable.length;
        tabbable[to].focus();
      }
    });

    // Escape while focus is still on the trigger (menu open, nothing focused
    // inside it — the panel's own handler never sees the key).
    trigger.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && surface.isOpen()) {
        e.stopPropagation();
        setOpen(false, true);
      }
      if (opts.roving && (e.key === "ArrowUp" || e.key === "ArrowDown") && !surface.isOpen()) {
        e.preventDefault();
        setOpen(true, true);
      }
    });

    /* ── Hover opening ───────────────────────────────────────────────────
     * Opt-in per surface, and only for the Help row: it is the one whose
     * contents a caller browses rather than aims at, and "obvious that there
     * are nested items here" is something a hover demonstrates better than any
     * glyph can. The account menu deliberately does NOT get this — it holds
     * Logout, and a menu containing a destructive-ish action should not appear
     * because a pointer passed over it.
     *
     * Both delays are intent filters, and they are asymmetric on purpose. ~160ms
     * to open, so a pointer travelling THROUGH the row on its way to the
     * account block does not flash a menu at it. ~260ms to close, so the
     * diagonal from the row to the panel — which briefly leaves both — does not
     * shut it in the caller's face. A CLICK pins: once pinned, leaving does
     * not close, and only Escape, an outside click or a second click does. */
    if (opts.hoverOpen) {
      var openTimer = null;
      var closeTimer = null;
      var pinned = false;

      var clearTimers = function () {
        if (openTimer) { clearTimeout(openTimer); openTimer = null; }
        if (closeTimer) { clearTimeout(closeTimer); closeTimer = null; }
      };

      var enter = function () {
        clearTimers();
        if (surface.isOpen()) return;
        openTimer = setTimeout(function () { setOpen(true, false); }, 160);
      };
      var leave = function () {
        clearTimers();
        if (pinned || !surface.isOpen()) return;
        closeTimer = setTimeout(function () { setOpen(false, false); }, 260);
      };

      root.addEventListener("mouseenter", enter);
      root.addEventListener("mouseleave", leave);
      // The panel is a child of `root`, so mouseenter/leave on the wrapper
      // already covers the travel between row and panel — but only because the
      // panel is positioned INSIDE it. Guard the assumption rather than rely on
      // it silently: if the panel is ever re-parented, this keeps working.
      panel.addEventListener("mouseenter", clearTimers);
      panel.addEventListener("mouseleave", leave);

      trigger.addEventListener("click", function () { pinned = surface.isOpen(); });
      surface.onClosed = function () { pinned = false; clearTimers(); };

      // A pointer that never leaves (the menu closed under it by Escape or by
      // an outside click) must not be treated as still hovering.
      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape") { pinned = false; clearTimers(); }
      });
    }

    openSurfaces.push(surface);
    return surface;
  }

  /* ── Close everything on a route change ────────────────────────────────
   * Three kinds of navigation reach a rail page: a full load (pagehide), a
   * history move (popstate), and — on /chat, where opening a conversation
   * rewrites the URL without a load — a pushState. The first two are events;
   * the third is not, so the History methods are wrapped. Without this an open
   * menu survives a conversation switch, floating over a page it no longer
   * describes. */
  function closeAll() {
    openSurfaces.forEach(function (s) {
      // One surface's close must never break the caller's navigation — this
      // runs inside the History wrapper below, on somebody else's code path.
      try { s.close(false); } catch (err) { /* a menu that will not shut is not worth a broken pushState */ }
    });
  }

  /* Published, because the rail's menus contain controls whose own handlers
   * need the menu gone — and those handlers used to close it by hand, naming
   * the panel they expected to be in. `chat_onboarding.js` closed
   * `#userMenuPanel` because "Start over onboarding" lived in the account menu
   * when it was written; the item moved to the `?` and the close silently
   * started hiding a menu that was not open, leaving the one that was standing
   * behind the checklist it had just pinned. An id in someone else's module is
   * not a contract — this is. */
  window.railMenu = { closeAll: closeAll };
  window.addEventListener("pagehide", closeAll);
  window.addEventListener("popstate", closeAll);
  var lastPath = window.location.pathname;
  ["pushState", "replaceState"].forEach(function (m) {
    var orig = history[m];
    if (typeof orig !== "function") return;
    history[m] = function () {
      var r = orig.apply(this, arguments);
      // Only when the PATH actually changed. A pushState is not automatically a
      // route change, and this wrapper is process-wide: chat.js rewrites
      // `?session=` on every message send (`_syncSessionUrl`), and
      // admin_access.js pushes on every filter change and drawer toggle. Closing
      // the caller's open menu each time would have made an open account menu
      // impossible to use on /admin/access, and it is not what "close on route
      // change" was ever meant to mean.
      var now = window.location.pathname;
      if (now !== lastPath) {
        lastPath = now;
        closeAll();
      }
      return r;
    };
  });
  window.addEventListener("popstate", function () { lastPath = window.location.pathname; });

  /* ── Is the caller typing? ─────────────────────────────────────────────
   * The `?` shortcut is a bare printable character, so it must never fire
   * while a text field has focus — typing "why?" into the chat composer or
   * "sessions?" into the rail search would otherwise open a menu mid-word.
   * contenteditable covers the composer, which is not a <textarea>. */
  function isTyping(el) {
    if (!el) return false;
    if (el.isContentEditable) return true;
    var tag = el.tagName;
    if (tag === "TEXTAREA" || tag === "SELECT") return true;
    if (tag !== "INPUT") return false;
    // Checkboxes, radios and buttons take no text, so `?` is free there.
    return !/^(checkbox|radio|button|submit|reset|file|range|color)$/i.test(el.type || "text");
  }

  /* ── Accessible names for the 56px strip ────────────────────────────────
   * The collapsed rail hides every label with `visibility: hidden` — which is
   * load-bearing for the choreography (the boxes stay in flow, so peeking the
   * column open changes nothing but its width) and, as a side effect, removes
   * those labels from the accessibility tree along with the pixels. A row
   * whose only content is then an `aria-hidden` glyph has NO accessible name:
   * a screen reader reading the collapsed rail hears "link", "link", "link".
   *
   * The obvious fix — write `aria-label` on every row in the template — is the
   * one this rail has already argued against for the label chip: two sources
   * for one string is how a renamed row ends up named twice. So the label is
   * still authored once, in the row, and MIRRORED here: copied to `aria-label`
   * while the rail is collapsed, removed again when it expands and the real
   * text comes back. Derived, never authored, so it cannot drift.
   *
   * Rows that already carry their own `aria-label` (the onboarding launchers,
   * whose name is a whole sentence about progress that chat_onboarding.js
   * keeps current, and the `?`) are left alone — they have a name in both
   * states already, and overwriting it would replace a better one with a
   * worse one.
   */
  function syncCollapsedNames(rail) {
    var collapsed = rail.classList.contains("rail-icon-mode");
    var rows = rail.querySelectorAll(".rail-i, .rail-user, .rail-help-btn");
    Array.prototype.forEach.call(rows, function (row) {
      var mine = row.getAttribute("data-rail-name-mirrored");
      var current = row.getAttribute("aria-label");

      // Someone else owns this name — leave it alone, in BOTH directions.
      //
      // The dangerous case is a row this function mirrored EARLIER whose name
      // another module has since rewritten: the onboarding launchers render
      // `aria-label` only when the journey could be read, so on a rail that
      // loads collapsed with no journey the mirror stamps "Set up Agnes", then
      // chat_onboarding.js writes the real "Continue setup — 4 of 6 steps
      // complete" over it, and the next EXPAND deleted that sentence because
      // the flag still said the label was ours. Comparing against what we
      // actually wrote is what makes the ownership claim true rather than
      // merely asserted.
      if (current != null && current !== mine) return;

      if (!collapsed) {
        if (mine != null) {
          row.removeAttribute("aria-label");
          row.removeAttribute("data-rail-name-mirrored");
        }
        return;
      }
      var label = row.querySelector(".rail-i-label, .rail-user-txt b");
      var text = label && label.textContent.trim();
      if (!text) return;
      row.setAttribute("aria-label", text);
      // The VALUE, not a flag: it is the receipt that lets the check above tell
      // "still ours" from "overwritten by its real owner".
      row.setAttribute("data-rail-name-mirrored", text);
    });
  }

  function init() {
    var rail = document.querySelector("nav.rail");
    if (rail) {
      syncCollapsedNames(rail);
      new MutationObserver(function () { syncCollapsedNames(rail); })
        .observe(rail, { attributes: true, attributeFilter: ["class"] });
    }

    /* ── The `?` help menu ── */
    var help = wire({
      root: document.getElementById("railHelpMenu"),
      trigger: document.getElementById("railHelpTrigger"),
      panel: document.getElementById("railHelpPanel"),
      roving: true,
      // See the note on hover opening: Help browses, the account menu aims.
      hoverOpen: true,
    });

    /* ── The account menu ──
     * `data-rail-menu-wired` is on the wrapper in _app_rail.html; see the
     * header for why it is authored there rather than set from here. */
    wire({
      root: document.getElementById("userMenu"),
      trigger: document.getElementById("userMenuTrigger"),
      panel: document.getElementById("userMenuPanel"),
      roving: true,
    });

    /* ── The collapsed chat flyout ──
     * Only intercepts while the rail is actually a 56px strip. Expanded, the
     * lists are right there in the column and the row is a plain link to
     * /chats, which is what it has always been. */
    var chatsTrigger = document.querySelector("[data-chats-flyout-trigger]");
    var chatsPanel = document.getElementById("rail-history-panel");
    var history_ = document.getElementById("rail-history");
    if (chatsTrigger && chatsPanel && history_ && rail) {
      var flyout = wire({
        root: history_,
        trigger: chatsTrigger,
        panel: chatsPanel,
        roving: false,
        shouldIntercept: function () {
          return rail.classList.contains("rail-icon-mode");
        },
        // `#rail-history-panel` is the conversation region's ordinary layout
        // box in the expanded rail, not a popover — setting `hidden` on it
        // would blank the chat list for every caller who never collapses. The
        // flyout is a CLASS on the region instead (`.is-open`, rail.css), which
        // the core already toggles for every surface.
        usesHidden: false,
        // The hover peek and a pinned flyout are two answers to one question,
        // and both at once is a 240px overlay sliding under an open panel —
        // the flyout is a descendant of the <nav>, so `.rail:hover` matches
        // while the pointer is inside it.
        //
        // `.rail-flyout-open` and NOT the existing `.rail-no-peek`, which was
        // the first attempt: that class belongs to rail_toggle.js, which
        // REMOVES it on the next pointermove outside the rail — and the flyout
        // opens beside the rail, so moving onto the panel is exactly such a
        // move. The suppression was stripped by the other owner on the way to
        // the thing it existed to protect. Every peek rule in rail.css carries
        // both gates; see the note there.
        onToggle: function (open) {
          rail.classList.toggle("rail-flyout-open", open);
          if (!open) {
            chatsPanel.style.top = "";
            return;
          }
          // Open LEVEL with the bubble that opened it, then clamp so a long
          // list never runs off the bottom of the viewport. Measured at open
          // time rather than pinned in CSS: what sits above this row (the
          // lockup, the search box, New chat) is not a constant, and a panel
          // anchored to a guessed offset drifts the moment any of it changes.
          var top = chatsTrigger.getBoundingClientRect().top;
          var maxH = Math.min(560, window.innerHeight - 32);
          chatsPanel.style.top = Math.max(16, Math.min(top, window.innerHeight - 16 - maxH)) + "px";
        },
      });
      // "dialog", not the bare `true` that ARIA treats as "menu": this module's
      // whole argument for the flyout is that it is NOT a menu — no `role`, Tab
      // to move through it, and per-row "⋮" menus that do their own arrow
      // handling. Announcing a menu and opening a panel of links is a worse
      // failure than announcing nothing.
      chatsTrigger.setAttribute("aria-haspopup", "dialog");
      chatsTrigger.setAttribute("aria-expanded", "false");
      chatsTrigger.setAttribute("aria-controls", "rail-history-panel");

      /* One "New chat", two elements, and they must not behave differently.
       *
       * The strip's `+` is `#new-chat`, which chat.js binds on /chat to reset
       * the conversation IN PLACE. The flyout's row is a plain <a href="/chat">,
       * because two elements cannot share that id. On every other page the two
       * are identical — the href navigates to a clean /chat. On /chat itself
       * they were not: the flyout's copy reloaded the page you were already on
       * and took anything in the composer with it, while the `+` one row away
       * did not.
       *
       * So on /chat the flyout row defers to the element that owns the
       * behaviour. Guarded on the binding actually being there (chat.js is only
       * loaded on the chat page); anywhere else the href is correct and is left
       * alone. */
      var flyoutNew = chatsPanel.querySelector("[data-chats-flyout-new]");
      var inPlaceNew = document.getElementById("new-chat");
      if (flyoutNew && inPlaceNew && window.location.pathname === "/chat") {
        flyoutNew.addEventListener("click", function (e) {
          if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
          e.preventDefault();
          if (flyout) flyout.close(false);
          inPlaceNew.click();
        });
      }
      if (flyout && chatsPanel.hasAttribute("hidden")) chatsPanel.removeAttribute("hidden");
    }

    /* ── `?` opens help from anywhere ── */
    document.addEventListener("keydown", function (e) {
      if (e.key !== "?" || e.altKey || e.ctrlKey || e.metaKey) return;
      if (isTyping(document.activeElement)) return;
      // Not from under a modal. These trap focus, so a menu opened behind the
      // overlay is one the caller can neither see nor dismiss — and worse, the
      // open() below focuses its first item, pulling focus OUT of the dialog
      // into an invisible panel.
      //
      // `[role="dialog"]` is the load-bearing half of this selector and the
      // native `dialog[open]` is the afterthought: #issue-dialog — the one this
      // menu's own "Report a problem" opens — is a plain
      // `<div role="dialog">` (_issue_dialog.html), so a guard written only
      // against `<dialog open>` misses the single most likely case. `isTyping`
      // does not cover it either: focus sitting on the screenshot checkbox or
      // Cancel is not a text field.
      if (document.querySelector('[role="dialog"]:not([hidden]), dialog[open], .modal.is-open')) return;
      if (!help) return;
      e.preventDefault();
      if (help.isOpen()) help.close(true);
      else help.open();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
