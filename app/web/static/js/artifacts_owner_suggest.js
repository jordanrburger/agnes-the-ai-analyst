/* =====================================================================
 * artifacts_owner_suggest.js — owner typeahead in the /artifacts search box.
 *
 * The page embeds the scoped owner set (`#art-owner-options`: the owners of
 * what the current view and its structured filters could list — never
 * narrowed by the text search or an owner filter already in place), so no
 * request is made here. As the person types, owners whose name or email
 * local part word-prefix-matches the query (case- and accent-insensitive:
 * "masek" finds "Mašek") are offered as "Owner: <name>". Choosing one
 * navigates to the exact owner filter (`data-owner-url`, `__OWNER__`
 * replaced), which keeps the view/status/sort/other filters and drops the
 * text search and paging — the same URL the owner cell in a row links to.
 *
 * WAI-ARIA combobox: the input carries role=combobox / aria-expanded /
 * aria-controls / aria-activedescendant, the suggestions are a listbox of
 * options. Nothing is auto-selected: Enter accepts only a suggestion the
 * person moved to with the arrow keys, otherwise it submits the normal
 * text search. Escape closes. Every string goes through textContent.
 *
 * `matches` mirrors `_owner_matches` in app/web/router.py (the no-JS
 * fallback links); it is exported for tests when loaded under Node.
 * ===================================================================== */
(function () {
  "use strict";

  const MAX_SHOWN = 8;

  function fold(text) {
    return String(text || "")
      .normalize("NFKD")
      .replace(/\p{M}/gu, "")
      // Upper then lower approximates Python's casefold() (the fallback
      // matcher): "ß" -> "SS" -> "ss", which toLowerCase() alone leaves as-is.
      .toUpperCase()
      .toLowerCase()
      // Capital sharp S ("ẞ") lowers to "ß" without expanding.
      .replace(/ß/g, "ss");
  }

  function words(text) {
    return fold(text).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  }

  function matches(query, name, email) {
    const tokens = words(query);
    if (!tokens.length) return false;
    // The email domain takes no part: a company domain would match everyone.
    const hay = words(name).concat(words(String(email || "").split("@")[0]));
    return tokens.every(function (t) {
      return hay.some(function (w) { return w.startsWith(t); });
    });
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { fold: fold, matches: matches };
  }
  if (typeof document === "undefined") return;

  const input = document.querySelector("[data-owner-suggest]");
  const list = document.getElementById("art-owner-suggest");
  const data = document.getElementById("art-owner-options");
  if (!input || !list || !data) return;

  let owners = [];
  try {
    owners = JSON.parse(data.textContent || "[]");
  } catch (_err) {
    owners = [];
  }
  if (!Array.isArray(owners) || !owners.length) return;

  const urlTemplate = input.getAttribute("data-owner-url") || "";
  const truncated = input.hasAttribute("data-owner-truncated");
  let shown = [];
  let active = -1;

  function optionNodes() {
    return list.querySelectorAll('[role="option"]:not([aria-disabled="true"])');
  }

  function close() {
    list.hidden = true;
    list.replaceChildren();
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    shown = [];
    active = -1;
  }

  function setActive(index) {
    const nodes = optionNodes();
    active = index;
    nodes.forEach(function (node, i) {
      const on = i === index;
      node.classList.toggle("is-active", on);
      node.setAttribute("aria-selected", on ? "true" : "false");
    });
    if (index >= 0 && nodes[index]) {
      input.setAttribute("aria-activedescendant", nodes[index].id);
      nodes[index].scrollIntoView({ block: "nearest" });
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  }

  function choose(index) {
    const owner = shown[index];
    if (!owner || !urlTemplate) return;
    window.location.assign(urlTemplate.replace("__OWNER__", encodeURIComponent(owner.id)));
  }

  function note(text) {
    const li = document.createElement("li");
    li.className = "art-owner-suggest__note";
    li.setAttribute("role", "option");
    li.setAttribute("aria-disabled", "true");
    li.textContent = text;
    return li;
  }

  function render() {
    const query = input.value;
    const matched = query.trim()
      ? owners.filter(function (o) { return matches(query, o.name, o.email); })
      : [];
    if (!matched.length) {
      // A capped owner set may simply not contain the person being typed:
      // say so instead of silently offering nothing.
      if (truncated && query.trim()) {
        shown = [];
        list.replaceChildren(note("Not every owner is listed — press Enter to search all artifacts"));
        active = -1;
        input.removeAttribute("aria-activedescendant");
        list.hidden = false;
        input.setAttribute("aria-expanded", "true");
      } else {
        close();
      }
      return;
    }
    shown = matched.slice(0, MAX_SHOWN);
    list.replaceChildren();
    shown.forEach(function (owner, i) {
      const li = document.createElement("li");
      li.id = "art-owner-opt-" + i;
      li.className = "art-owner-suggest__opt";
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", "false");
      const name = document.createElement("span");
      name.className = "art-owner-suggest__name";
      name.textContent = "Owner: " + owner.name;
      li.appendChild(name);
      if (owner.email && owner.email !== owner.name) {
        const email = document.createElement("span");
        email.className = "art-owner-suggest__email";
        email.textContent = owner.email;
        li.appendChild(email);
      }
      // mousedown, not click: keep focus in the input (no blur-close first).
      li.addEventListener("mousedown", function (event) {
        event.preventDefault();
        choose(i);
      });
      list.appendChild(li);
    });
    const more = matched.length - shown.length;
    if (more > 0) list.appendChild(note(more + " more… keep typing to narrow"));
    if (truncated) list.appendChild(note("Not every owner is listed — press Enter to search all artifacts"));
    active = -1;
    input.removeAttribute("aria-activedescendant");
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  input.addEventListener("input", render);
  input.addEventListener("focus", function () {
    if (input.value.trim()) render();
  });
  input.addEventListener("blur", close);
  input.addEventListener("keydown", function (event) {
    if (list.hidden) {
      if (event.key === "ArrowDown" && input.value.trim()) {
        render();
        if (shown.length) {
          event.preventDefault();
          setActive(0);
        }
      }
      return;
    }
    if (!shown.length) {
      // Only the "not every owner is listed" note is open: nothing to move
      // to, and Enter must still submit the normal text search.
      if (event.key === "Escape") event.preventDefault();
      if (event.key === "Escape" || event.key === "Enter") close();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive(active + 1 >= shown.length ? 0 : active + 1);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive(active <= 0 ? shown.length - 1 : active - 1);
    } else if (event.key === "Enter") {
      if (active >= 0) {
        event.preventDefault();
        choose(active);
      } else {
        close(); // let the form submit the normal text search
      }
    } else if (event.key === "Escape") {
      event.preventDefault();
      close();
    }
  });
})();
