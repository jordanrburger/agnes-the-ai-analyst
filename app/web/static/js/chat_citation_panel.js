// app/web/static/js/chat_citation_panel.js
/* =====================================================================
 * The citation, beside the answer.
 *
 * Every chip under an answer names something the number came from. Clicking
 * one used to be a NAVIGATION — the catalog, the Definitions page, the file's
 * Library page — so checking what counts as revenue, or what is actually in
 * `subscriptions_monthly`, cost the reader the conversation they were
 * checking it against (#2258, and the cost #1134 was filed to avoid in the
 * first place). A reader mid-answer and unsure of a number will not pay that;
 * they stop asking instead.
 *
 * So the chip opens a panel next to the thread, for all four citable kinds.
 * The page it used to go to stays one click away in the foot, in a new tab,
 * for when the whole registry — or the lineage, or the file itself — is what
 * you actually want.
 *
 * ── This file knows nothing about metrics, tables or corpora ──────────────
 *
 * `GET /api/chat/citation?kind=&ref=` answers with a generic shape — eyebrow,
 * title, summary, provenance, facts, code blocks, lists, columns,
 * cross-references, one door — and this renders exactly that. The four kinds
 * answer to four different access rules (a metric is dropped when it reads a
 * table outside your stack; a table is gated on Data Package membership AND
 * has its column list filtered again by its access policy; the glossary is
 * deliberately open to any authenticated caller; a document resolves only
 * inside collections you can reach) and not one of those is a rule a browser
 * should hold a copy of. The server applies them; a denial arrives as a 403
 * whose sentence is printed verbatim, and nothing of the thing itself comes
 * with it.
 *
 * That is also why adding a fifth kind is a server change and not a change
 * here.
 *
 * Every server string lands via textContent. Nothing here builds markup out
 * of a ref, a description or a filename.
 * ===================================================================== */

import { iconEl } from "./chat_icons.js";

//: Chip kinds that open here — `app.chat.sources.VERIFIABLE_KINDS`, which is
//: every kind except `assumption`. An assumption names nothing to open.
export const CITATION_PANEL_KINDS = new Set(["table", "metric", "glossary", "document"]);

//: One right-hand slot, shared with the session-files drawer. Both are fixed
//: to the same edge and both make the thread narrower at desktop width, so
//: two open at once is two panels in one place. Each announces itself, each
//: closes on hearing another — the handshake lives here and in `chat.js`'s
//: files drawer, and neither imports the other.
const SIDE_PANEL_EVENT = "chat:side-panel-open";

let ui = null;
//: What to focus when the panel closes — the chip that opened it, so a
//: keyboard reader lands back on the sentence they were reading.
let opener = null;
//: Where the reader came from INSIDE the panel. A metric offers the tables it
//: reads, a term offers its cross-references: following one and having no way
//: back would replace a lost conversation with a lost definition.
let trail = [];
//: Guards against a slow fetch painting over a panel the reader has since
//: pointed at something else (or closed).
let requestSeq = 0;
//: What the panel is currently showing, so the chip that opened it can close
//: it again.
let shown = null;
//: The conversation the reader is in, so a page opened from the foot knows
//: what Back means. Set by chat.js, which owns the current session id.
let returnTo = null;
//: NOTE on the verdict: it rides the CLAIM object, never a module-level
//: variable. A verdict belongs to the source claim rendered under ONE answer
//: — "a tool call in this turn touched this" — so a cross-reference the
//: server offered from inside the panel has none, and Back has to restore the
//: one the claim it returns to came with. Carried on the claim, both fall out
//: for free; held in a global, following a verified metric's table reported
//: the metric's evidence for a table nothing ran on. (Devin Review.)

/** Tell the panel which conversation it is attached to. */
export function setCitationReturn(chatId) {
  returnTo = chatId || null;
}

/** `href` plus where to come Back to. The session id travels, never a URL:
 *  the server builds the one link out of it (`router._chat_return`), so
 *  nothing here can point a Back link off-site. */
function withReturn(href) {
  if (!returnTo) return href;
  return href + (href.includes("?") ? "&" : "?") + "from_chat=" + encodeURIComponent(returnTo);
}

function el(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text != null) n.textContent = text;
  return n;
}

function ensureUi() {
  if (ui) return ui;
  const root = el("aside", "cloud-chat-cite-panel");
  root.id = "chat-citation-panel";
  root.hidden = true;
  root.setAttribute("role", "complementary");
  root.setAttribute("aria-labelledby", "chat-citation-title");
  root.setAttribute("tabindex", "-1");

  const head = el("header", "cloud-chat-cite-head");
  const heading = el("div", "cloud-chat-cite-heading");
  const eyebrow = el("p", "cloud-chat-cite-eyebrow");
  const title = el("h2", "cloud-chat-cite-title");
  title.id = "chat-citation-title";
  heading.appendChild(eyebrow);
  heading.appendChild(title);

  const back = el("button", "cloud-chat-cite-back");
  back.type = "button";
  back.hidden = true;
  back.appendChild(iconEl("arrow-left"));
  back.appendChild(el("span", null, "Back"));
  back.addEventListener("click", () => {
    const prev = trail.pop();
    if (prev) paintClaim(prev, { keepTrail: true });
  });

  const close = el("button", "cloud-chat-cite-close");
  close.type = "button";
  close.setAttribute("aria-label", "Close");
  close.setAttribute("data-tip", "Close");
  close.appendChild(iconEl("x"));

  head.appendChild(heading);
  head.appendChild(close);
  root.appendChild(head);
  root.appendChild(back);

  const body = el("div", "cloud-chat-cite-body");
  root.appendChild(body);

  const foot = el("footer", "cloud-chat-cite-foot");
  root.appendChild(foot);

  document.body.appendChild(root);
  close.addEventListener("click", () => closeCitationPanel());

  ui = { root, eyebrow, title, back, body, foot, close };
  return ui;
}

export function isCitationPanelOpen() {
  return !!ui && !ui.root.hidden;
}

export function closeCitationPanel(returnFocus = true) {
  requestSeq += 1;
  if (!ui || ui.root.hidden) return;
  ui.root.hidden = true;
  document.body.classList.remove("chat-citation-open");
  trail = [];
  const back = opener;
  opener = null;
  if (returnFocus && back && back.isConnected) back.focus();
}

/** Open the panel on `claim` ({kind, ref}). `anchor` is the chip that asked,
 *  and is where focus goes back to on close. Returns false for a kind this
 *  panel does not answer for, so the caller can leave the link alone. */
export function openCitationPanel(claim, anchor) {
  const kind = claim && claim.kind;
  const ref = ((claim && claim.ref) || "").trim();
  if (!CITATION_PANEL_KINDS.has(kind) || !ref) return false;
  // Clicking the chip the panel is already showing closes it — the chip is
  // the control, and a control that only ever turns something on is half a
  // control. Returns true either way: the navigation must still be cancelled,
  // or the chip's second click leaves for the page.
  //
  // Keyed on the ANCHOR as well as the claim, and that is not belt-and-braces:
  // two answers in one conversation routinely cite the same table, and on
  // claim equality alone the second one's chip closed the panel the first had
  // opened and threw focus back to the first chip — a chip that did the
  // opposite of what it says, in the commonest shape there is. (Devin Review.)
  if (isCitationPanelOpen() && opener === anchor && shown && shown.kind === kind && shown.ref === ref) {
    closeCitationPanel();
    return true;
  }
  if (anchor) opener = anchor;
  trail = [];
  paintClaim({ kind, ref, verified: claim.verified === undefined ? null : claim.verified }, { keepTrail: true });
  return true;
}

/** Follow a link INSIDE the panel — a metric's table, a term's
 *  cross-reference. Same render, but the current claim is pushed so Back
 *  means something. */
function followClaim(claim, current) {
  // `current` goes onto the trail WITH its verdict, so Back restores it. The
  // thing being followed is a cross-reference the server offered, not a claim
  // this answer made, so it carries none of its own.
  if (current) trail.push(current);
  paintClaim({ kind: claim.kind, ref: claim.ref, verified: null }, { keepTrail: true });
}

function paintClaim(claim, { keepTrail } = {}) {
  const u = ensureUi();
  shown = claim;
  if (!keepTrail) trail = [];
  u.eyebrow.textContent = "";
  u.title.textContent = claim.ref;
  u.foot.replaceChildren();
  u.back.hidden = trail.length === 0;
  u.body.replaceChildren(el("p", "cloud-chat-cite-status", "Loading…"));
  u.root.hidden = false;
  document.body.classList.add("chat-citation-open");
  document.dispatchEvent(new CustomEvent(SIDE_PANEL_EVENT, { detail: "citation" }));
  u.root.focus();

  const seq = ++requestSeq;
  load(claim)
    .then((res) => paint(seq, claim, res))
    .catch(() => paint(seq, claim, { status: "error" }));
}

async function load(claim) {
  const url = `/api/chat/citation?kind=${encodeURIComponent(claim.kind)}&ref=${encodeURIComponent(claim.ref)}`;
  const r = await fetch(url, { headers: { Accept: "application/json" } });
  if (r.status === 403) return { status: "denied", detail: await detailOf(r) };
  if (!r.ok) return { status: "error" };
  return await r.json();
}

/** The server's own sentence about a denial. It names the table, or the
 *  package, and says what to ask for — more use than anything this file could
 *  invent, and a paraphrase here would be a second copy of the access rule. */
async function detailOf(r) {
  try {
    const body = await r.json();
    return typeof (body && body.detail) === "string" ? body.detail : "";
  } catch {
    return "";
  }
}

function paint(seq, claim, res) {
  if (seq !== requestSeq || !ui) return;
  const u = ui;
  u.body.replaceChildren();
  u.foot.replaceChildren();
  u.back.hidden = trail.length === 0;

  if (res.status === "denied") {
    u.eyebrow.textContent = "";
    u.title.textContent = claim.ref;
    u.body.appendChild(stateBlock("You cannot open this", res.detail || "It is outside what you have access to.", "is-denied"));
    return;
  }
  if (res.status === "error") {
    u.eyebrow.textContent = "";
    u.title.textContent = claim.ref;
    const block = stateBlock("Could not load this", "The request did not come back.");
    const retry = el("button", "cloud-chat-cite-retry", "Try again");
    retry.type = "button";
    retry.addEventListener("click", () => paintClaim(claim, { keepTrail: true }));
    block.appendChild(retry);
    u.body.appendChild(block);
    return;
  }

  u.eyebrow.textContent = res.eyebrow || "";
  u.title.textContent = res.title || claim.ref;

  // The one thing the sources row exists to say. The chip renders three
  // states — a tool call in this turn used this, none did, or there was
  // nothing to check against — and `renderSourcesChips` calls the middle one
  // "the point of the whole feature". Clicking the chip now opens THIS, so a
  // panel that dropped the verdict would answer "is this number trustworthy?"
  // with an authoritative-looking definition and no trace of the doubt.
  const line = _verdictLine(claim);
  if (line) u.body.appendChild(line);

  if (res.subtitle && res.subtitle !== res.title) {
    const sub = el("p", "cloud-chat-cite-sub");
    sub.appendChild(el("code", null, res.subtitle));
    u.body.appendChild(sub);
  }

  // Which semantic model declares this, or that nothing does. A reader
  // checking a number wants to know whether they are looking at the governed
  // definition or one somebody typed in — the whole reason the sources row
  // exists is that question, one level up.
  if (res.defined_in_label) {
    const row = el("p", "cloud-chat-cite-model");
    row.appendChild(iconEl("layers"));
    row.appendChild(el("span", null, res.defined_in_label));
    (res.defined_in || []).forEach((m, i) => {
      if (i) row.appendChild(document.createTextNode(" · "));
      if (m.href) {
        const a = el("a", null, m.title);
        // Carries the conversation, the same as the foot's door — every way
        // OUT of this panel comes back to the same place.
        a.href = withReturn(m.href);
        // The model's own page is a page, not a panel — it opens in a new tab
        // for the same reason the foot's door does.
        a.target = "_blank";
        a.rel = "noopener";
        row.appendChild(a);
      } else {
        row.appendChild(el("span", null, m.title));
      }
    });
    u.body.appendChild(row);
  }

  if (res.status === "missing") u.body.appendChild(stateBlock(missingTitle(claim.kind), res.detail || ""));

  // Several accessible files answer to the same name (`document` only) — a
  // wrong guess would be worse than no link, but a full list is neither: it
  // is exactly what the reader needs to pick the one the answer meant, and
  // it is scoped by the caller's own access the same way a single match is
  // (#2591). Rendered right under the state block that explains why there is
  // no single door, same placement `missing`'s near-misses would use.
  if (res.status === "ambiguous") {
    u.body.appendChild(stateBlock(ambiguousTitle(claim.kind), res.detail || ""));
    if ((res.candidates || []).length) u.body.appendChild(candidateList(res.candidates));
  }

  if (res.summary) u.body.appendChild(el("p", "cloud-chat-cite-desc", res.summary));

  // A note on something that RESOLVED — no columns profiled yet, a file still
  // being processed. Deliberately not the boxed state block above and
  // deliberately unheaded: it is an absence, not a warning, and a heading over
  // it ("Heads up") made a missing column list read like something had gone
  // wrong. It sits under the description because it qualifies the thing, and
  // you have to know what the thing is first.
  //
  // `missing` and `ambiguous` both already said `detail` inside their own
  // state block above — repeating it here would print the same sentence
  // twice.
  if (res.status !== "missing" && res.status !== "ambiguous" && res.detail) {
    u.body.appendChild(el("p", "cloud-chat-cite-note", res.detail));
  }

  if ((res.facts || []).length) {
    const dl = el("dl", "cloud-chat-cite-meta");
    res.facts.forEach((f) => {
      dl.appendChild(el("dt", null, f.label));
      dl.appendChild(el("dd", null, f.value));
    });
    u.body.appendChild(dl);
  }

  (res.blocks || []).forEach((b) => {
    const pre = el("pre", "cloud-chat-cite-code");
    pre.appendChild(el("code", null, b.code));
    u.body.appendChild(section(b.label, pre));
  });

  if ((res.columns || []).length) u.body.appendChild(section(`Columns (${res.columns.length})`, columnList(res.columns)));

  (res.lists || []).forEach((l) => {
    const ul = el("ul", "cloud-chat-cite-list");
    (l.items || []).forEach((item) => {
      const li = el("li");
      if (l.code) li.appendChild(el("code", null, item));
      else li.textContent = item;
      ul.appendChild(li);
    });
    u.body.appendChild(section(l.label, ul));
  });

  if ((res.terms || []).length) {
    const row = el("div", "cloud-chat-cite-refs");
    res.terms.forEach((t) => row.appendChild(refButton(t, claim)));
    u.body.appendChild(section(refsLabel(res), row));
  }

  if (res.preview) renderDocumentPreview(seq, u, res);

  if (res.href) {
    const link = el("a", "cloud-chat-cite-open", res.href_label || "Open the full page");
    // …and once you are there, Back means the conversation. Every one of these
    // pages otherwise backs out to the Library or the catalog — somewhere the
    // reader has never been, in the middle of a session they were reading. The
    // session id travels, never a URL: the server builds the one link out of
    // it (`router._chat_return`), so nothing here can point a Back link
    // off-site.
    link.href = withReturn(res.href);
    // New tab on purpose: the panel exists so the conversation survives being
    // curious, and the foot must not undo that.
    link.target = "_blank";
    link.rel = "noopener";
    link.appendChild(iconEl("external-link"));
    u.foot.appendChild(link);
  }

  if (res.source_url && window.AgnesMarkdown && window.AgnesMarkdown.isSafeUrl(res.source_url)) {
    const source = el("a", "cloud-chat-cite-open", "Open in source");
    source.href = res.source_url;
    source.target = "_blank";
    source.rel = "noopener noreferrer";
    source.appendChild(iconEl("external-link"));
    u.foot.appendChild(source);
  }
}

function _verdictLine(claim) {
  const verdict = claim ? claim.verified : null;
  if (verdict === true) {
    const ok = el("p", "cloud-chat-cite-verdict is-ok");
    ok.appendChild(iconEl("circle-check"));
    ok.appendChild(el("span", null, "A tool call in this answer used this."));
    return ok;
  }
  if (verdict === false) {
    const bad = el("p", "cloud-chat-cite-verdict is-unverified");
    bad.appendChild(iconEl("triangle-alert"));
    bad.appendChild(el("span", null, "No tool call in this answer touched this — it was named, nothing ran on it."));
    return bad;
  }
  // `null` is "nothing to check against", which the chip also says by staying
  // neutral. Silence here matches it.
  return null;
}

function missingTitle(kind) {
  if (kind === "metric") return "No metric with this id";
  if (kind === "glossary") return "Not in the glossary";
  if (kind === "table") return "No table with this id";
  return "No file matches this citation";
}

//: `document` is the only kind that resolves ambiguous today, but the title
//: stays keyed on `kind` rather than hardcoded — the same shape `missingTitle`
//: already uses — so a second kind could grow this outcome later without the
//: client inventing a new convention for it.
function ambiguousTitle(kind) {
  if (kind === "document") return "More than one file matches this citation";
  return "More than one match";
}

/** What the cross-reference row is called depends on why it is there: a
 *  missing term's neighbours are leads, not references. */
function refsLabel(res) {
  if (res.status === "missing") return "Terms that mention it";
  if (res.kind === "metric") return "Reads from";
  return "See also";
}

function section(label, node) {
  const wrap = el("section", "cloud-chat-cite-section");
  if (label) wrap.appendChild(el("h3", "cloud-chat-cite-section-title", label));
  wrap.appendChild(node);
  return wrap;
}

function columnList(columns) {
  const ul = el("ul", "cloud-chat-cite-cols");
  columns.forEach((c) => {
    const li = el("li");
    li.appendChild(el("span", "cloud-chat-cite-col-name", c.name));
    if (c.type) li.appendChild(el("span", "cloud-chat-cite-col-type", c.type));
    // A masked column is not a column you can read the values of, and the
    // page that lists it says so; a panel that quietly dropped the badge
    // would be the friendlier of two answers and the wrong one.
    if (c.masked) li.appendChild(el("span", "cloud-chat-cite-col-masked", "masked"));
    ul.appendChild(li);
  });
  return ul;
}

/** The ambiguous branch's list of accessible files sharing a name — real
 *  navigational links (unlike `refButton`'s buttons, which re-open THIS
 *  panel on another claim), one per candidate the server matched. New tab,
 *  same reason the foot's `res.href` door is: picking one to check must not
 *  cost the reader the conversation they came from, which is the whole
 *  problem this panel exists to solve. The session id travels the same way,
 *  never as a URL the server did not build. */
function candidateList(candidates) {
  const ul = el("ul", "cloud-chat-cite-candidates");
  candidates.forEach((c) => {
    const li = el("li");
    const a = el("a", "cloud-chat-cite-candidate", c.title);
    a.href = withReturn(c.url);
    a.target = "_blank";
    a.rel = "noopener";
    li.appendChild(a);
    const meta = [c.collection, c.path].filter(Boolean).join(" — ");
    if (meta) li.appendChild(el("span", "cloud-chat-cite-candidate-meta", meta));
    ul.appendChild(li);
  });
  return ul;
}

function refButton(ref, current) {
  // Neither registry has it: stated, never linked. A reference to something
  // that no longer exists must not look clickable — a dead control is worse
  // than an unlinked word, and the Definitions page draws the same values the
  // same way.
  if (!ref.kind) {
    const dead = el("span", "cloud-chat-cite-ref is-dead", ref.label);
    dead.title = "No definition with this name";
    return dead;
  }
  const b = el("button", "cloud-chat-cite-ref", ref.label);
  b.type = "button";
  b.addEventListener("click", () => followClaim({ kind: ref.kind, ref: ref.ref }, current));
  return b;
}

function stateBlock(title, body, extraClass) {
  const wrap = el("div", `cloud-chat-cite-state${extraClass ? " " + extraClass : ""}`);
  wrap.appendChild(el("p", "cloud-chat-cite-state-title", title));
  if (body) wrap.appendChild(el("p", "cloud-chat-cite-state-body", body));
  return wrap;
}

/** A document's own words, from the collections preview endpoint — the one
 *  place that knows whether this caller may read a tiered collection's text,
 *  how to page it, and what to do with a format a panel cannot draw. This
 *  file asks it and renders the answer; it decides nothing. */
function renderDocumentPreview(seq, u, res) {
  const holder = el("div", "cloud-chat-cite-preview");
  // The heading is added only once there is something under it. Rendering
  // "PREVIEW" first and then "No preview is available for this format"
  // underneath it built a labelled empty box, which reads as something
  // failing rather than as something absent.
  const sec = section(null, holder);
  u.body.appendChild(sec);
  holder.appendChild(el("p", "cloud-chat-cite-status", "Loading the text…"));
  const label = () => sec.insertBefore(el("h3", "cloud-chat-cite-section-title", "Preview"), holder);
  fetch(res.preview.url, { headers: { Accept: "application/json" } })
    .then((r) => (r.ok ? r.json() : null))
    .then((p) => {
      if (seq !== requestSeq || !ui) return;
      holder.replaceChildren();
      if (!p) {
        holder.appendChild(el("p", "cloud-chat-cite-status", "Could not load the preview."));
        return;
      }
      // Whatever text came back, whatever the `kind`. A PDF or an image
      // carries its ingested text alongside `kind: "pdf"`/`"image"` — the
      // server attaches it deliberately, for exactly the readers that cannot
      // draw the medium, and its own comment says a PDF usually HAS text.
      // Keying on `kind === "text"` threw that away and told the reader to go
      // open the file, which is the answer this panel exists to avoid giving.
      if (p.text) {
        label();
        const pre = el("pre", "cloud-chat-cite-excerpt");
        pre.appendChild(el("code", null, p.text));
        holder.appendChild(pre);
        if (p.truncated) holder.appendChild(el("p", "cloud-chat-cite-status", "Showing the beginning of this file."));
      } else {
        holder.appendChild(el("p", "cloud-chat-cite-status", p.reason || "This file opens in the full preview."));
      }
      // …and the medium itself still deserves a door: the text is what it
      // SAYS, not what it looks like, and a deck or a chart is often both.
      // Withheld only for `kind: "none"`, where the modal would open and
      // repeat the sentence above.
      if (p.kind !== "none" && p.kind !== "text" && typeof window.openFilePreview === "function") {
        const open = el("button", "cloud-chat-cite-retry", "Open the preview");
        open.type = "button";
        open.addEventListener("click", () =>
          window.openFilePreview({
            previewUrl: res.preview.url,
            filename: res.title,
            detailHref: res.href,
          }),
        );
        holder.appendChild(open);
      }
    })
    .catch(() => {
      if (seq !== requestSeq || !ui) return;
      holder.replaceChildren(el("p", "cloud-chat-cite-status", "Could not load the preview."));
    });
}

// Escape closes, wherever focus is — the panel is not modal (the thread stays
// readable and clickable beside it), so it cannot rely on holding focus.
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && isCitationPanelOpen()) closeCitationPanel();
});

// Another panel claimed the slot.
document.addEventListener(SIDE_PANEL_EVENT, (e) => {
  if (e.detail !== "citation" && isCitationPanelOpen()) closeCitationPanel(false);
});
