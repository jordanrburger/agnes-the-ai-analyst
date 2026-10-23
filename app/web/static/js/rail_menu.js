/* =====================================================================
 * rail_menu.js — the rail's two menus and its collapsed chat flyout.
 *
 * Three surfaces, one behaviour, hence one module:
 *
 *   #railHelpMenu   (role=menu)
 *   #userMenu       (role=menu)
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
      if (open && window.railPopover) {
        document.querySelectorAll(".rail-getstarted.is-open").forEach(function (card) {
          window.railPopover.close(card);
        });
      }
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

      // Inside a radiogroup (the account panel's theme switcher) the arrow
      // keys are the radios' own: they change the selection natively. Roving
      // focus must not intercept them there — it moved focus out of the
      // switcher onto a menu item instead of switching the theme (Devin
      // Review on #2523). Tab handling below still applies, so the switcher
      // stays inside the trap.
      var inRadioGroup = e.target && e.target.closest && e.target.closest('[role="radiogroup"], input[type="radio"]');

      var items = itemsIn(panel);
      if (!items.length) return;
      var at = items.indexOf(document.activeElement);

      if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !inRadioGroup) {
        e.preventDefault();
        var step = e.key === "ArrowDown" ? 1 : -1;
        var next = at === -1 ? (step === 1 ? 0 : items.length - 1)
                             : (at + step + items.length) % items.length;
        items[next].focus();
        return;
      }
      if ((e.key === "Home" || e.key === "End") && !inRadioGroup) {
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

  function placeChip(e) {
    var row = e.target && e.target.closest && e.target.closest(".rail-i, .rail-toggle");
    if (!row) return;
    var nav = row.closest("nav.rail");
    if (nav) nav.classList.remove("rail-chip-hidden");
    var box = row.getBoundingClientRect();
    row.style.setProperty("--rail-chip-y", box.top + box.height / 2 + "px");
    row.style.setProperty("--rail-chip-visibility", "visible");
  }

  var IS_MAC = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || "");
  var SHORTCUTS = IS_MAC
    ? { search: "⌘K", "new-chat": "⇧⌘O", toggle: "⌘\\" }
    : { search: "Ctrl K", "new-chat": "Ctrl Shift O", toggle: "Ctrl \\" };

  function syncShortcutText() {
    document.querySelectorAll("[data-shortcut-key]").forEach(function (el) {
      var text = SHORTCUTS[el.getAttribute("data-shortcut-key")];
      if (text) el.textContent = text;
    });
    document.querySelectorAll("[data-shortcut-label]").forEach(function (el) {
      var text = SHORTCUTS[el.getAttribute("data-shortcut-label")];
      if (text) el.setAttribute("data-shortcut-text", text);
    });
  }

  function modalOpen() {
    var dialogs = document.querySelectorAll('[role="dialog"], dialog');
    for (var d = 0; d < dialogs.length; d++) {
      var dlg = dialogs[d];
      if (dlg.open || (dlg.offsetWidth > 0 && getComputedStyle(dlg).visibility !== "hidden")) return true;
    }
    return false;
  }

  function startNewChat(e) {
    if (e.repeat || e.defaultPrevented) return;
    if (!(e.metaKey || e.ctrlKey) || !e.shiftKey || e.altKey) return;
    if (e.code !== "KeyO" && String(e.key).toLowerCase() !== "o") return;
    if (modalOpen()) return;
    var link = document.getElementById("new-chat");
    var search = document.getElementById("agnes-search");
    var canChat = !!link || (!!search && search.dataset.canChat === "1");
    if (!canChat) return;
    e.preventDefault();
    if (link) link.click();
    else window.location.assign("/chat");
  }

  function wireShortcutsDialog() {
    var dialog = document.getElementById("rail-shortcuts");
    var opener = document.getElementById("rail-shortcuts-open");
    if (!dialog || !opener) return;
    if (typeof dialog.showModal !== "function") {
      opener.remove();
      return;
    }
    opener.addEventListener("click", function () {
      if (!dialog.open) dialog.showModal();
    });
    dialog.addEventListener("click", function (e) {
      if (e.target === dialog || (e.target.closest && e.target.closest("[data-rail-shortcuts-close]"))) dialog.close();
    });
    dialog.addEventListener("close", function () {
      var trigger = document.getElementById("railHelpTrigger");
      if (trigger && trigger.offsetParent !== null) trigger.focus();
    });
  }

  function publishBarHeight(rail) {
    if (!rail) return;
    var narrow = window.matchMedia("(max-width: 1024px)");
    var root = document.documentElement;
    function publish() {
      if (rail.classList.contains("is-nav-open")) return;
      if (narrow.matches) {
        var height = rail.getBoundingClientRect().height;
        var top = parseFloat(getComputedStyle(rail).top) || 0;
        root.style.setProperty("--rail-bar-h", height + "px");
        root.style.setProperty("--rail-bar-bottom", top + height + "px");
      } else {
        root.style.removeProperty("--rail-bar-h");
        root.style.removeProperty("--rail-bar-bottom");
      }
    }
    publish();
    if (typeof ResizeObserver === "function") new ResizeObserver(publish).observe(rail, { box: "border-box" });
    if (narrow.addEventListener) narrow.addEventListener("change", publish);
    else if (narrow.addListener) narrow.addListener(publish);
  }

  function wirePhoneMenu(rail) {
    var toggle = document.getElementById("rail-collapse-toggle");
    if (!toggle || !rail) return;
    var narrow = window.matchMedia("(max-width: 1024px)");
    function setNavOpen(open) {
      if (open === rail.classList.contains("is-nav-open")) return;
      if (open) document.documentElement.style.setProperty("--rail-bar-h", rail.offsetHeight + "px");
      rail.classList.toggle("is-nav-open", open);
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      toggle.setAttribute("aria-label", open ? "Close menu" : toggle.classList.contains("has-unread") ? "Menu — new notifications" : "Menu");
      if (!open) closeAll();
    }
    var onWidthChange = function (e) {
      if (!e.matches) setNavOpen(false);
    };
    if (narrow.addEventListener) narrow.addEventListener("change", onWidthChange);
    else if (narrow.addListener) narrow.addListener(onWidthChange);
    toggle.addEventListener("click", function () {
      setNavOpen(!rail.classList.contains("is-nav-open"));
    });
    rail.addEventListener("click", function (e) {
      if (e.target.closest && e.target.closest(".cloud-chat-list-link")) setNavOpen(false);
    }, true);
    document.addEventListener("click", function (e) {
      if (!rail.classList.contains("is-nav-open") || rail.contains(e.target)) return;
      if (e.target.closest && e.target.closest("dialog")) return;
      setNavOpen(false);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Tab" || !rail.classList.contains("is-nav-open") || e.defaultPrevented) return;
      if (!rail.contains(document.activeElement) || rail.querySelector('[aria-haspopup][aria-expanded="true"]:not(#rail-collapse-toggle)')) return;
      var stops = focusablesIn(rail);
      if (!stops.length) return;
      var first = stops[0];
      var last = stops[stops.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape" || !rail.classList.contains("is-nav-open") || e.defaultPrevented) return;
      if (document.querySelector("dialog[open]") || rail.querySelector('[aria-haspopup][aria-expanded="true"]:not(#rail-collapse-toggle)')) return;
      setNavOpen(false);
      toggle.focus();
    });
  }

  function init() {
    syncShortcutText();
    wireShortcutsDialog();
    document.addEventListener("keydown", startNewChat);
    var rail = document.querySelector("nav.rail");
    wirePhoneMenu(rail);
    publishBarHeight(rail);
    if (rail) {
      syncCollapsedNames(rail);
      new MutationObserver(function () { syncCollapsedNames(rail); })
        .observe(rail, { attributes: true, attributeFilter: ["class"] });
      rail.addEventListener("pointerover", placeChip);
      rail.addEventListener("focusin", placeChip);
      rail.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && rail.classList.contains("rail-icon-mode")) rail.classList.add("rail-chip-hidden");
      });
    }

    /* ── The `?` help menu ── */
    var help = wire({
      root: document.getElementById("railHelpMenu"),
      trigger: document.getElementById("railHelpTrigger"),
      panel: document.getElementById("railHelpPanel"),
      roving: true,
    });

    wire({
      root: document.getElementById("railDocsMenu"),
      trigger: document.getElementById("railDocsTrigger"),
      panel: document.getElementById("railDocsPanel"),
      roving: true,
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
        onOpen: function () {
          var first = chatsPanel.querySelector(".cloud-chat-list-link, [data-chats-flyout-all]");
          if (first) first.focus();
        },
        onToggle: function (open) {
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
      chatsPanel.addEventListener("click", function (e) {
        if (e.target.closest && e.target.closest(".cloud-chat-list-link")) flyout.close(false);
      }, true);
      chatsTrigger.setAttribute("aria-haspopup", "dialog");
      chatsTrigger.setAttribute("aria-expanded", "false");
      chatsTrigger.setAttribute("aria-controls", "rail-history-panel");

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
      // "Open" is a STATE, not an attribute. #issue-dialog — the one this
      // menu's own "Report a problem" opens — is a plain `<div role="dialog">`
      // that sits in the DOM on every page with issue reporting, closed,
      // without `hidden`; its CSS shows it off `.is-open` (issue_report.js).
      // A guard written as `[role="dialog"]:not([hidden])` matched that
      // closed dialog and blocked the shortcut on every such page (Devin
      // Review on #2523). So: a dialog counts as open when it is rendered —
      // laid out and visible — which covers the native `<dialog open>`, the
      // class-driven overlays and the `hidden` ones alike. `isTyping` does
      // not cover the dialog case either: focus on its screenshot checkbox or
      // Cancel is not a text field.
      if (modalOpen()) return;
      if (!help) return;
      e.preventDefault();
      if (help.isOpen()) {
        help.close(true);
        return;
      }
      var navToggle = document.getElementById("rail-collapse-toggle");
      if (navToggle && navToggle.offsetWidth > 0 && navToggle.getAttribute("aria-expanded") !== "true") navToggle.click();
      help.open();
    });
  }

  var UNREAD_REFRESH_MS = 60000;

  function cappedCount(n) {
    return n < 100 ? String(n) : "99+";
  }

  function bellLabel(c) {
    var parts = [];
    if (c.needs_you > 0) {
      parts.push(cappedCount(c.needs_you) + " need you");
      if (c.needs_you_new > 0) parts.push(cappedCount(c.needs_you_new) + " new");
    }
    if (c.updates_unread > 0) parts.push(c.updates_unread + (c.updates_unread === 1 ? " unread update" : " unread updates"));
    return parts.length ? "Inbox — " + parts.join(", ") : "Inbox";
  }

  function marker(row, doc, attr, className) {
    var el = row.querySelector("[" + attr + '="notifications"]');
    if (!el) {
      el = doc.createElement("span");
      el.setAttribute(attr, "notifications");
      el.setAttribute("aria-hidden", "true");
      var dot = attr === "data-rail-badge" ? row.querySelector('[data-rail-dot="notifications"]') : null;
      row.insertBefore(el, dot);
    }
    el.className = className;
    return el;
  }

  function syncUnreadBadge(counts, doc) {
    var root = doc.documentElement;
    var waiting = root.dataset.look === "next" && root.hasAttribute("data-agents-inbox-next") ? (counts.agents_need_you || 0) + (counts.admin_signals || 0) : 0;
    var c = {
      needs_you: (counts.needs_you || 0) + waiting,
      needs_you_new: counts.needs_you_new || 0,
      updates_unread: counts.updates_unread || 0,
    };
    var news = c.needs_you_new > 0 || c.updates_unread > 0;
    var menu = doc.getElementById("rail-collapse-toggle");
    if (menu) {
      menu.classList.toggle("has-unread", news);
      menu.classList.toggle("is-quiet", news && c.needs_you_new === 0);
      if (menu.getAttribute("aria-expanded") !== "true") {
        menu.setAttribute("aria-label", news ? "Menu — new notifications" : "Menu");
      }
    }
    var row = doc.getElementById("nav-notifications");
    if (!row) return;
    row.setAttribute("aria-label", bellLabel(c));
    if (c.needs_you > 0) {
      var badgeClass = (c.needs_you_new > 0 ? "rail-i-attn" : "rail-i-attn is-quiet") + (c.needs_you > 99 ? " is-wide" : "");
      var badge = marker(row, doc, "data-rail-badge", badgeClass);
      badge.textContent = cappedCount(c.needs_you);
      badge.setAttribute("title", c.needs_you + (c.needs_you === 1 ? " item needs you" : " items need you"));
    } else {
      var oldBadge = row.querySelector('[data-rail-badge="notifications"]');
      if (oldBadge) oldBadge.remove();
    }
    if (c.updates_unread > 0) {
      marker(row, doc, "data-rail-dot", "rail-i-dot");
    } else {
      var oldDot = row.querySelector('[data-rail-dot="notifications"]');
      if (oldDot) oldDot.remove();
    }
  }

  function wireUnreadRefresh(win, doc) {
    if (!doc.getElementById("nav-notifications")) return;
    var inFlight = false;
    function refresh() {
      if (inFlight || doc.visibilityState === "hidden") return;
      inFlight = true;
      win.fetch("/api/notifications/unread-count", { credentials: "same-origin", headers: { Accept: "application/json" } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (body) {
          if (body && typeof body.needs_you === "number") syncUnreadBadge(body, doc);
        })
        .catch(function () {})
        .then(function () { inFlight = false; });
    }
    doc.addEventListener("visibilitychange", refresh);
    win.addEventListener("focus", refresh);
    win.addEventListener("pageshow", function (e) { if (e && e.persisted) refresh(); });
    win.setInterval(refresh, UNREAD_REFRESH_MS);
  }

  window.AgnesRailUnread = { sync: syncUnreadBadge, wire: wireUnreadRefresh, label: bellLabel };

  function wireAgentUnreadDot() {
    var toggle = document.getElementById("rail-collapse-toggle");
    if (!toggle) return;
    var base = toggle.getAttribute("aria-label") || "";
    var suffix = " \u2014 unread agent messages";
    document.addEventListener("agnes:agent-conversations-updated", function (event) {
      var rows = (event.detail && event.detail.rows) || [];
      var groups = (event.detail && event.detail.channels) || [];
      var unread = rows.some(function (row) { return row.unread; }) ||
        groups.some(function (group) { return (group.channels || []).some(function (c) { return c.unread > 0; }); });
      toggle.classList.toggle("has-agent-unread", unread);
      toggle.setAttribute("aria-label", unread && base.indexOf(suffix) === -1 ? base + suffix : base);
    });
  }

  function start() {
    init();
    wireUnreadRefresh(window, document);
    wireAgentUnreadDot();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
