---
paths: ["web/**", "app/web/**"]
---

# Frontend: some pages currently have two heads

While the React migration runs, a migrated page exists twice — a React page and
the Jinja twin it came from, at `/_legacy<path>` — and the two share page CSS,
legacy JS modules and the `:root` token namespace. Changing one head without
the other is the characteristic defect of this migration.

**Which pages, and which files:** `web/mirrors.json`. Do not keep a copy of
that list here — the registry changes with every flip and this file must not
grow with it. It lists page-level shared files only; a change to an asset every
page inherits (design-system tokens, `base_ds.html`, the SPA shell, global JS)
gets no notice and is verified by running the gates on every page.

**You do not have to remember the list.** Editing a file that belongs to a
mirrored page hands you a `frontend-mirror:` notice naming the twin
(`scripts/frontend_mirror_notice.py`, a `PostToolUse` hook). When it fires:
change both heads, or state in the PR body why one side is deliberately
different.

**Building something new rather than migrating?**

- A brand-new page is React with `"spa": true, "legacy": false` — no Jinja
  twin, no mirror entry.
- A feature on a page that has not been migrated stays in Jinja; it does not
  pull that page's migration forward. If the feature really needs the React
  head, flip the page in its own PR first, then build on top.
- Add no new global file under `app/web/static/css/` or `app/web/static/js/`,
  and type every new endpoint (`response_model`) from its first commit.

Full rules: `docs/frontend-spa.md` → *Building a new feature while the
migration is running*.
