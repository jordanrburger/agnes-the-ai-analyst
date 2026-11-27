# User documentation (`app/user_docs/`)

The end-user guide for Agnes — getting started, best practices, how each
feature works — lives in this repository and ships inside the Docker image.
Every instance serves it for the build it runs:

| Surface | What |
|---|---|
| `/documentation`, `/documentation/<slug>` | the web pages; account menu → **Documentation**, command palette, and a search box (`?q=`) |
| `GET /api/documentation` (`?q=`, `?limit=`), `GET /api/documentation/{slug}` | list/search, and one page as Markdown |
| `agnes docs list [TERM…]`, `agnes docs show <slug> [--raw]` | the CLI |
| `documentation_search`, `documentation_get` | MCP — how the chat agent (and any MCP client) answers "how do I…?" |

All four read `app/documentation.py`, the one loader. The chat agent is told
to use them by its web-guide skill
(`app/initial_workspace_default/.claude/skills/agnes-web-guide/SKILL.md` →
*Product documentation*).

## Why the pages live here, and under `app/`

The docs live with the code so a change that alters what a user sees updates
its page **in the same pull request** — a documentation site maintained
somewhere else is an afterthought that drifts. They are under `app/` rather
than `docs/` because `.dockerignore` excludes `docs/` from the image;
`tests/test_user_docs.py::test_the_docs_directory_ships_in_the_image` keeps it
that way.

Shipping per instance (rather than one public site) was the decision because
instances differ — in branding, in which features are on, and in navigation —
and a page served by the instance can adapt to all three.

## Page format

One page per file, `app/user_docs/<slug>.md` (lowercase, digits, hyphens;
`api` is reserved for `/documentation/api`):

```markdown
---
title: Asking good questions
summary: One sentence, shown on the index and in search results.
section: Getting started
order: 20
requires: agent_profiles   # optional
audience: admin            # optional
---

Body in Markdown. No H1 — the title is rendered from front matter.

## A section
```

- `section` is one of `app/documentation.py::SECTIONS`; `order` sorts within
  it.
- `requires` names a gate in `FEATURE_GATES` (`artifacts`, `data_apps`,
  `agent_profiles`, `issue_reports`, `mcp_connector_ui`, `metric_governance`, `news`,
  `bigquery_passthrough`, `agent_conversations`, `agent_topics`,
  `autonomous_agent`, `standing_instructions`, `chat_channels`, `agent_panel`,
  `agent_instruction_history`, `graph_source_anchors`, `copilot_conversation_background_runs`,
  `artifact_knowledge_spaces`, `better_search`, `mcp_edge_identity`, `artifact_live_cursors`, `artifact_recently_opened`, `artifact_guests`,
  `people`, `directory`). The page is
  listed and served only while that feature is on, read live — each gate is
  the same predicate that draws the feature's own nav entry. A link to a
  hidden page from another page renders as plain text, never a 404. To gate a
  new feature's page, add its predicate to `FEATURE_GATES`.
- A link to an in-app page that only exists while a feature is on (`/agents`,
  `/artifacts`, `/mcp-connect`, …) degrades to text the same way when that
  feature is off. The list is `GATED_PATHS` in `app/documentation.py`; add a
  row when a new page is feature-gated. A row is keyed by the path, by
  `path#anchor`, or by `path?query` for a tab a query string selects
  (`/me/issues?scope=assigned`); a link passes only while the gate of every
  row it matches is on, so a tab of a gated page needs both.
- `audience: admin` marks a page written for admins (shown to everyone, in
  the *For admins* section, so a user can see what to ask for).

## Writing rules

- **Never give directions by screen position.** Navigation differs per
  instance: a left rail, a top bar, a customer's own navigation. "Click
  Library in the sidebar" is wrong somewhere. Name the page and link its
  path — `Open [Library](/library)` — which works everywhere. "From the
  account menu" is fine: every layout has one. The test rejects *sidebar*,
  *the rail*, *top bar*, *top-right* and similar.
- **Links must be live for the reader.** An in-app link must be a destination
  `tests/test_user_docs.py::test_in_app_links_point_at_live_pages` accepts (a
  static SPA route, a signed-in page in `app/web/router.py`, an admin-nav
  destination, `/privacy`), and reachable by
  the page's audience: a page members read names an admin-only destination in
  plain text, and a feature-gated destination has its row in `GATED_PATHS`. A
  docs link names an existing slug (and an existing heading, if it has `#anchor`).
  Retired browse URLs redirect into `/library` — link `/library`.
- **Placeholders:** `{{ brand }}` (the instance's short brand name) and
  `{{ server_url }}` (its URL, for shell examples). Nothing else.
- **Nothing customer-specific.** These files ship to every customer.
- **Accuracy over coverage.** The chat agent repeats these pages as fact.
  Verify a label against the template that renders it, a command against its
  `--help`; leave out what you cannot confirm.
- Write for business users first; put CLI and technical detail in clearly
  marked subsections. Include a *Tips* / *Best practices* section where it
  fits — that is what users asked for.

## Keeping it true

`CONTRIBUTING.md`'s sync-map makes updating the affected page part of any
user-visible change. `tests/test_user_docs.py` catches the mechanical half —
a dead link, a positional direction, a malformed page. Whether the prose is
still *right* is a review question: when you change a label, a default or a
permission, grep `app/user_docs/` for it.
