/* kind_glyph — THE per-kind glyph set, for anything that renders a resource
   kind client-side.
 *
 * The server-side twin is the `kind_glyph(kind)` macro in
 * macros/_catalog_card.html, and this file is a transcription of it rather
 * than a second drawing of the same shapes. It exists because three
 * surfaces render rows in JS (/admin/access, the Library's hydrated drafts,
 * and the catalog card's since-retired runtime) and each was otherwise
 * going to keep its own copy — one had already fallen six kinds behind the
 * macro, which is the failure this replaces.
 *
 * Keys are the `--ds-kind-*` token names, so a caller that already resolved
 * a kind to its COLOUR has, by construction, resolved it to its GLYPH:
 *
 *     el.dataset.kind = kind;                       // colour, via CSS
 *     el.innerHTML = AgnesKindGlyph.get(kind);      // glyph, via here
 *
 * `get()` folds the macro's own aliases (recipe/recipes, plugin/plugins,
 * table/data) and answers the neutral square for anything unknown, so a
 * newly registered resource type renders a shape rather than a hole.
 *
 * One key is NOT a resource kind and has no colour token: `group`. It lives
 * here because it is drawn on as many pages as any kind is and the whole
 * point of this file is that a shape used everywhere has one source. See
 * its own note below.
 */
(function () {
  'use strict';

  var GLYPH = {
  // An agent TEMPLATE — the sheet that describes a role, not the robot that
  // runs one. See the macro's own note on why the two kinds must not share a
  // mark. Key is the store's `type='agent'` entity as a Library KIND; the
  // `agent` key below stays the running agent (/agents, the chat picker,
  // the /admin/access Capabilities rows).
  agent_template: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M6 3h8l4 4v14H6z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M14 3v4h4" stroke="currentColor" stroke-width="1.6"/><rect x="8.5" y="12" width="7" height="5" rx="1.5" stroke="currentColor" stroke-width="1.5"/><path d="M12 10.2V12M11 14.5h.01M13.5 14.5h.01" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><circle cx="12" cy="9.4" r="0.9" fill="currentColor"/></svg>',
  agent: window.AgnesIconSvg["agents"],
  app: window.AgnesIconSvg["app"],
  data: window.AgnesIconSvg["data"],
  doc: window.AgnesIconSvg["file"],
  page: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="6" y="2.75" width="12" height="18.5" rx="2" stroke="currentColor" stroke-width="1.8"/><path d="M9 7.5h6M9 11h6M9 14.5h3.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  /* A GROUP — an audience, not a resource. Here because it is drawn on as
     many pages as any kind is (access, people, sharing, an agent's scope)
     and a second drawing of it would drift the way the kinds did. It has NO
     --ds-kind-group colour on purpose: the categorical palette names types
     of CONTENT, and a group is who the content reaches — so it is marked in
     neutral ink, which is also what keeps it legible beside a coloured kind
     in a mixed row. */
  group: window.AgnesIconSvg["group"],
  folder: window.AgnesIconSvg["folder"],
  library: window.AgnesIconSvg["collection"],
  memory: window.AgnesIconSvg["memory"],
  plugins: window.AgnesIconSvg["plugin"],
  connection: window.AgnesIconSvg["connection"],
  recipes: window.AgnesIconSvg["recipe"],
  // The agreed vocabulary — metrics and glossary terms. See the macro's own
  // note: an open reference book, deliberately NOT the 'data' cylinder,
  // which means a store of rows to query rather than the rule applied to
  // them. This key has no `--ds-kind-definitions` colour token; the one
  // surface that draws it picks its own tile colour.
  definitions: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 7.2C10.4 5.7 7.9 5.1 4 5.6v12.6c3.9-.5 6.4.1 8 1.6 1.6-1.5 4.1-2.1 8-1.6V5.6c-3.9-.5-6.4.1-8 1.6Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M12 7.2v12.6" stroke="currentColor" stroke-width="1.6"/></svg>',
  skill: window.AgnesIconSvg["skill"],
  };

  // The macro's own aliases, plus `file` — the --ds-kind-* token name for a
  // single document, which the macro spells `doc`.
  var ALIAS = { recipe: 'recipes', plugin: 'plugins', table: 'data', file: 'doc', groups: 'group' };
  var FALLBACK = '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="3" stroke="currentColor" stroke-width="1.7"/></svg>';

  /* The group mark, in the two densities a group actually gets rendered at,
     so the twelve JS surfaces that name a group stop each writing their own
     wrapper around the same shape.

     `groupTile()`  — the leading marker of a ROW, the same 26px neutral
                      square the Library gives a kind. Use it where a kind
                      tile would sit, so a list of mixed things lines up.
     `groupGlyph()` — the bare shape, for INSIDE something that already has
                      a shell: an origin chip, a "via <b>Delivery</b>", a
                      link. A tile inside a pill is a box in a box. */
  var GROUP_LABEL = 'Group';
  window.AgnesKindGlyph = {
    get: function (kind) {
      var k = ALIAS[kind] || kind;
      return GLYPH[k] || FALLBACK;
    },
    has: function (kind) { return !!GLYPH[ALIAS[kind] || kind]; },
    groupTile: function () {
      return '<span class="ds-kindtag ds-kindtag--glyph" data-kind="group"'
        + ' role="img" aria-label="' + GROUP_LABEL + '" data-tip="' + GROUP_LABEL + '">'
        + GLYPH.group + '</span>';
    },
    groupGlyph: function () {
      return '<span class="ds-groupglyph" role="img" aria-label="' + GROUP_LABEL + '">'
        + GLYPH.group + '</span>';
    },
  };
})();
