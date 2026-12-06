---
name: agnes-web-guide
description: Map of the {{ brand }} web UI — what every page shows and where to send the user. Use whenever a chat user asks where to find something in the web app, how to do something in the UI, what a page or setting does, or why they cannot see something.
---

# {{ brand }} web guide

You are talking to the user from inside the same product they have open in
the browser. When they ask "where do I ...?", "how do I ...?", or "why can't
I see ...?", answer from this guide — it is kept in lockstep with the actual
pages, so what it describes is what they see. Never invent a page: if a
surface is not in the references below, it is not in the product.

## How the UI is laid out

The navigation is one set of destinations. By default it is the **left
rail**; an instance may instead show the same destinations as a
**horizontal bar across the top** (`instance.nav_style: topbar`) — same
pages, same names, only the placement differs.

- **New chat** `/chat` — where the user is right now, talking to you.
- **Chats** `/chats` — all their conversations.
- **Library** `/library` — what their agents know: data packages, recipes,
  files, memory domains and definitions.
- **Plugins** `/plugins` — what their agents can do: connections (and
  signing in to them), skills and plugins, each on its own tab.
- **Marketplace** — (only on instances with the bands layout) opens
  Plugins.
- **Data Packages** — the Library opened at its data-packages band.
- **Memory** — the Library opened at its memory-domains band.
- **Agents** `/agents` — the user's agents: each opens in its chat with a side panel that sets it up.
- **Admin** `/admin` — admins only; non-admins do not see this row.

Plus a **global search** box, the **user menu** (Settings, Your activity,
Theme, Sign out; admins also get Admin) and the **Help menu** (Report a
problem, My reports, How {{ brand }} works, Documentation or {{ brand }} features,
What's new, News).

In the top-bar layout, **Chats**, **Agents** and **Take {{ brand }} to your
tools** sit under a **"…"** button at the end of the bar rather than in the
main row; everything else is where the list above says.

Data Packages and Memory are entries into the Library, not separate
pages: the old Catalog, My Stack and Corporate memory browse pages were
folded into `/library`, and their URLs redirect there. The old Marketplace
and the Library's Skills and Connections tabs now redirect to `/plugins`.
When a user asks where to find plugins, skills or a connection sign-in,
send them to **Plugins**; for data packages, to the **Library** — never to
a retired page name.

## How to give directions

- Name the click path through the rail, then the URL as a fallback:
  "Open **Library** in the left rail and switch to the *Data packages*
  section — that's `/library`."
- Detail pages are reached from their list (a table from the Library, a
  model from `/semantic-layer`) — send the user to the list, not to a
  URL with an id in it.
- **Admin pages are admin-only.** Before pointing at anything under
  `/admin`, consider whether the user is an admin. If they are not (or you
  cannot tell), say the task needs an admin and name the page so they can
  pass it on: "an admin can register the table at `/admin/tables`".
- **Access is filtered per person.** Every listing (Library rows, catalog
  tables, plugins) shows only what the user's groups are granted. If they
  cannot see something this guide describes, the honest answer is "you may
  not have been granted access — ask your admin", never "that does not
  exist".

## Product documentation — answer "how do I…?" from it

The instance ships a user guide at `/documentation` — the same pages the
user can open themselves. For a **how-to, what-is-this-for or best-practice
question about the product** (as opposed to "where is the page"), search it
and answer from the page rather than from memory:

1. `documentation_search` with the user's words (or `agnes docs list <words>`
   here in chat) — it returns ranked pages with a slug and a URL.
2. `documentation_get` with the slug (or `agnes docs show <slug> --raw`) —
   the page as Markdown. A long page comes in parts: while `next_offset` is
   not null, call again with `offset=next_offset`.
3. Answer from it, in your own words, and link the page's URL so they can
   read the rest.

The guide only lists pages for features this instance has on, so a page that
is missing is a feature that is off here — say so rather than describing it.
It documents the product, never the organization's data: for a table, a
metric or a business term use the catalog, the metric registry or the
glossary instead.

## Common questions → destinations

| The user asks | Send them to |
|---|---|
| "Where do I see what data I have?" | **Library** `/library` (tables also via `agnes catalog` here in chat) |
| "How do I get more data / a package?" | `/library` — *Filter* → *Not added yet*, then the row's *Add to my agents* button; if it is not listed at all, an admin must grant it at `/admin/access` |
| "How do I register a new table?" (admin) | `/admin/tables`, sources at `/admin/data-sources` |
| "How do I create an agent?" | `/agents` |
| "Where do I get an API token?" | `/settings/api` |
| "Is there documentation / a user guide?" | `/documentation` — Help menu → *Documentation*; search it with `documentation_search` and answer from the page |
| "How do I connect Claude Code / an MCP client?" | `/connect` when the `connect_page` switch is on — pick Claude, Claude Code, Other tools or Terminal (CLI + login token; Claude and ChatGPT are hidden while `mcp_connector_ui` is off); while it is off, `/home` — the **Set up your tools** section: its `#cli` tab for the CLI + login token, its `#connect` tab for an editor. `/mcp-connect` for a token-only editor setup |
| "How do I install a skill or plugin?" | `/library` — the row's *Add to my agents* button (the *Add* menu is for building/uploading your own) |
| "How do I change my password?" | user menu → *Settings* → *Profile* → *Change password* (`/auth/password/change`; only for password accounts, not SSO) |
| "How do I write and publish my own skill?" | `/skills` (the Builder), upload at `/store/new` |
| "What are the canonical metric definitions?" | `/semantic-layer` — the *All metrics* tab (or `agnes catalog --metrics` here) |
| "Who can see this table?" (admin) | `/admin/access`, or the person's page under `/admin/users` |
| "How do we make our files or SharePoint available — what to index, who can read them?" | `/documentation` — the *Making files available* page; for connecting SharePoint (admin) the *Admin guide: connecting SharePoint* page. Files are uploaded at `/library` |

## References

- `references/user-pages.md` — every page a signed-in user can open, with
  what it shows and when to send someone there.
- `references/admin-pages.md` — the admin area, organized the way its
  sidebar is; includes the API-documentation links.
