# My connections as a tool marketplace

Status: design, approved direction A by the product owner on 2026-10-19.
Mockups (not in the repo): direction A v2 shared in the design conversation.

## Why

`/me/connections` is where an employee connects their own accounts (Gmail,
Google Calendar, GitHub, Linear, Slack, Keboola projects, tools that need a
pasted key, personal data-source credentials) so Agnes can act as them. Today
it is a long vertical list of technical cards: raw source names
(`google_gmail`, `keboola_mcp_aws_eu`), "Uses your personal token — Agnes
calls this source as you", admin-only remedies ("No tools are enabled for this
source yet — open the admin page to introspect and grant them") and long
token-minting instructions inline. The product owner's verdict: too technical,
not oriented to business users. It should feel like a marketplace of options,
not an overview of technical settings.

Success: a business user lands on the page, recognises the tools by logo and
name, understands in one sentence what each gives them, sees which ones
colleagues already use, and connects one with a single click, without reading
anything technical.

## Goals

1. Present every tool the user may connect as a card in a searchable,
   filterable grid (direction A, "app store").
2. Show popularity on each card: how many people on this instance have the
   tool connected.
3. Explain, in plain words and before connecting, what Agnes may do with the
   tool, based on what the administrator actually enabled.
4. Make connection management (reconnect, disconnect, fix a problem) as clear
   as discovery.
5. Replace every admin-facing or technical message on the page with a
   user-facing one.

## Non-goals (this change)

- Showing which upstream account or workspace is connected (needs new identity
  metadata at connect time; planned as a follow-up).
- Deriving the Keboola region from a pasted project URL (follow-up).
- Recommendations, ratings or reviews. Popularity is a count, never a rating.
- Grouping tools by job-to-be-done (direction C) or curated recommendations
  (direction B). Both were considered and rejected: they need someone to keep
  curating groups or picks, and that will not happen.
- Changes to the admin MCP source pages.

## Anti-goals (would be a failure even if it works)

- Star ratings or anything that reads as a quality score.
- Revealing who uses a tool, directly or by small numbers.
- The page promising an action the administrator did not enable (a connected
  tool that then "does nothing" feels broken).
- Hiding a tool because of how it authenticates. Tools that need a pasted key
  stay in the catalog.
- Claims the product cannot back, e.g. "only you can see your data" or "Agnes
  cannot see other people's calendars".

## What the user sees

Page title "My connections" (the name the menu uses), one-line subtitle ("Connect your work accounts
so Agnes can help you with email, meetings and your team's tools. Each
connection uses your own account.").

Toolbar: search box; status filter `All` / `Connected` / `Needs attention`
(with a count when non-zero); category filter chips; sort, default
`Most popular`.

Card (one per tool):
- logo (catalog icon, monogram fallback), human name;
- status tag: `Connected`, `Not connected`, `Sign in again`, `Setup
  incomplete`, `API key` (a key-based tool not yet set up); plus `Popular` or
  `New` (see Popularity);
- one sentence on what it gives the user;
- popularity line "Used by N colleagues" with a small strength bar, or "Be one
  of the first to try it";
- access level: `View only` or `Can make changes`;
- one action: `Connect` (OAuth), `Set up` (pasted key), `Manage` (connected),
  `Reconnect` (expired or revoked).

Clicking a card opens a side panel (on narrow screens it stacks below):
logo, name, vendor and category, "Used by N colleagues"; **What Agnes can do**
(plain-language lines for the enabled access level) and one sentence on what it
cannot do when the access is view-only; **Try asking** with one example
question; a sign-in note ("You will sign in with your own account. Your
administrator decided what Agnes may do with it."); the primary action
(`Connect with Google`, `Connect with GitHub`, ... or the key form with short
numbered steps); once connected, `Try in chat`, `Test`, `Reconnect`,
`Disconnect`; a collapsed **Technical details** (tool count, sign-in method,
token expiry) at the bottom.

States the page must render in user language:
- **Setup incomplete:** connected, but the administrator enabled no actions for
  this user. Text: "You are connected, but your administrator has not enabled
  any actions yet." Admins additionally get a link to the source's admin page.
- **Sign in again:** the stored credential expired or was rejected.
- **No longer available to you:** the user still holds a credential but lost
  the grant; only `Disconnect` is offered.
- No catalog-only teasers: which tools appear follows rule 1 under "Rules
  settled during the builder check".

Keboola: sources that are regional instances of the same Keboola service
(today `keboola_mcp_aws_eu`, `_aws_us`, `_azure_ne`, `_gcp_eu`, `_gcp_us`)
collapse into one card "Keboola projects". Its status reads "N projects
connected"; the panel lists each region by human name (e.g. "EU (AWS)") with
its own status and action.

Personal data-source credentials (today `SourceCredentialCard`, e.g. a user's
own Google account for BigQuery) are cards in the same grid, category Data,
with the same states and actions.

## Popularity

- The number is the count of distinct users on the instance who currently hold
  a working credential for the tool (OAuth token or pasted key), across the
  whole instance, not per group. Decided by the product owner.
- For the merged Keboola card it is the count of distinct users with at least
  one regional connection.
- Below 3 users the count is not shown; the card says "Be one of the first to
  try it" instead, so nobody can be identified. (My call: threshold 3.)
- `Popular` marks the three most-connected tools, each with at least 3 users.
  (My call.)
- Names, avatars or any per-user data never leave the server. The coloured dots
  in the mockup are decoration, not people.
- Default sort is by this count, descending, ties by name.

## Data the page needs that the API does not return yet

`GET /api/me/connections` (`MyConnectionSource` in `app/api/me.py`) returns
id, raw name, `connect_hint`, `auth_kind`, stored/has_tools/can_act flags and
expiry. The page additionally needs, per tool:

- catalog identity (`catalog_slug`), display name, one-line description,
  category and icon. Display name and description come from the MCP catalog
  (`src/mcp_catalog_data.json`) when the source matches a catalog entry; a
  source without one falls back to its name made readable. (My call.)
- access level: view only vs can make changes, from whether the user's grants
  include any mutating tool of the source.
- curated "What Agnes can do" lines and one example question per access level:
  new optional fields on catalog entries. A source without them shows the
  access level sentence only. (My call; tool names are not good user copy.)
- the popularity count (and nothing else about other users).
- a "needs attention" reason when applicable (expired, rejected, setup
  incomplete).
- a family key so regional Keboola sources group into one card.

The catalog has no Gmail entry today (the `google_gmail` sources on dev and
prod were registered by URL). Add a Gmail entry and icon, and resolve a
source's catalog entry by endpoint when `catalog_slug` is empty, so
URL-registered sources still get name, logo and copy.

## Constraints

- React page, `IndexPage` archetype, built from the pattern catalogue
  (`web/src/patterns/README.md`): `IndexPage` `cards`, `ConnectionCard` /
  `SourceCard` style cards, `SidePanel` docked aside, the catalogue's filter
  and search patterns, `StatusMark`/tag words from the fixed vocabulary. A
  popularity line is not in the catalogue: extend the nearest pattern or ask
  for approval of a new one, per `.claude/rules/frontend-patterns.md`.
- Repo rules (CLAUDE.md): no comments in code; no new environment variable or
  config for any of this; app-state reads through the `*_repo()` factories; any
  repository method added to a frozen DuckDB↔PG pair lands on both; tests only
  as basic coverage of the new behaviour (main use case, the below-threshold
  refusal, one boundary); user documentation page under `app/user_docs/`
  updated in the same PR; a `changelog.d/` fragment; GLOSSARY.md checked for
  any new user-visible term.
- The popularity count is an aggregate computed on read; no new table.
- Copy is English (the product UI language).
- Works at phone width.

## Rollout

Merged to `main`, it reaches agnes.keboola.dev with the next `stable` image
(to be confirmed against the dev instance's current channel before relying on
it), and agnes.keboola.systems with the next release cut.

## Rules settled during the builder check

These were open after the first draft. Each is a call made by the design
author, not by the product owner, unless marked otherwise.

1. **Which tools appear.** Keep today's visibility rule in
   `app/services/per_user_connections.py::connection_statuses`: a member sees
   a per-user source when it is granted to them (tool grants or member access)
   or when they still hold a credential for it. A held credential without a
   grant renders as **No longer available to you** with only `Disconnect`.
   Admins today see every per-user source; in the marketplace they see the
   same grid as a member, and sources granted to nobody appear for admins
   only, in a collapsed section "Not offered to anyone yet" below the grid,
   each with a link to its admin page.
2. **Access level.** `Can make changes` when the user may actually call at
   least one enabled tool of the source whose `mutating` flag is true (the
   `allowed` result of `visible_passthrough_sources(user)` in
   `app/api/mcp_passthrough.py`, which applies `check_mutating` /
   `allow_mutating`); `View only` when the user may call enabled tools and none
   of the callable ones is mutating. A mutating tool the user sees but may not
   call does not make the source `Can make changes`. When the user has no
   enabled tool for the source (none granted, or the source not introspected
   yet) there is no access line and the card is `Setup incomplete` once
   connected.
3. **What counts for popularity.** A user counts for a tool when they hold a
   credential that `connection_statuses` would report as usable
   (`has_secret`): for OAuth the same `oauth_connection_usable` rule
   (a refreshable token counts even when its access token has expired), for
   pasted keys a stored secret. Grants and enabled tools do not matter; a
   rejected-at-call-time credential counts until it is replaced or removed.
   Personal data-source credentials count the same way (a connected
   credential). The count includes users who no longer have a grant; it is an
   aggregate and the product owner chose an instance-wide number.
4. **`Popular`** is computed over all tools on the instance, not over the
   viewer's list, so every user sees the same badges; a viewer may therefore
   see fewer than three.
5. **Where curated copy lives.** Display name, description, category, the
   "What Agnes can do" lines (one list for view-only, one for can-make-changes)
   and the example question are optional fields on entries of the shipped
   catalog `src/mcp_catalog_data.json`, English only, generic (no customer
   content). Logos stay bundled under `app/web/static/icons/mcp/<slug>.svg`.
   A source without a catalog match uses its name made readable, the
   monogram, category **Other**, no curated lines. Personal data-source
   credentials use category **Data** and a fixed one-line description per
   credential kind.
6. **Matching a source to the catalog.** Use the source's `catalog_slug` when
   set; otherwise match the source URL against catalog `endpoint`s (normalised:
   scheme, host, path without trailing slash). No admin-set field.
7. **Keboola grouping.** A source belongs to the Keboola family when its
   matched catalog slug starts with `keboola-`. The region label shown in the
   panel is that catalog entry's own name with the common "Keboola" prefix
   removed. Sources that match no Keboola catalog entry stay separate cards.
8. **Data-source credential cards** get the side panel with description,
   popularity, the connect or key form and management actions; they have no
   access line and no "What Agnes can do" list.
9. **Status words follow the design system.** A connection's sign-in state
   uses the existing `SignInStatus` pattern (`SIGN_IN_WORDS`: Connected, Sign in
   needed, Sign-in expired) in its quiet form, so connected cards carry no mark
   and only exceptions stand out. "Setup incomplete" and "No longer available
   to you" are plain reason text. `Popular` is the only badge. There is no
   `New` badge: a tool below the popularity threshold says "Be one of the
   first to try it". A pasted credential is called a **token** everywhere. The
   view tab for problems is **Needs you** and holds only what the viewer can
   fix themselves (Sign-in expired); Setup incomplete and No longer available
   to you stay out of it. UI copy calls each item a **connection** (GLOSSARY.md
   MCP Source), and keeps "tools" for the actions a connection offers. No new status word is added to
   `statusWords.ts`, and the popularity line is composed in
   `web/src/features/my-connections/`, not added to `web/src/patterns/`.
   (Changed after the UI review, which found the first version invented a
   second word for a state the catalogue already names.)
10. **Copy avoids glossary _Avoid_ words.** The UI never says "marketplace"
    or "connector" (GLOSSARY.md reserves Marketplace for skills and avoids
    connector); the page talks about "tools" and "connecting your accounts".
11. **Keboola region label** is the catalog entry name with the leading
    "Keboola" and the surrounding parentheses removed ("Keboola (EU / AWS)"
    becomes "EU / AWS").
12. **Try in chat** links to `/chat?q=<example question>` (the existing
    `chatHref` helper); it fills the composer and never auto-sends.

## Left to the builder

- Exact API shape (extend `MyConnectionSource` or add fields to the response)
  and how the count is computed efficiently.
- How "Try in chat" opens chat with the example question; omit the button if
  chat has no supported way to start with a prefilled prompt.
- Category chip labels: show only categories present in the user's list, using
  the catalog category names.
- Copy for the curated catalog lines of the entries in use today (Gmail,
  Google Calendar, GitHub, Linear, Slack, Keboola, Atlassian, Google Drive),
  following the plain-language style above.
- Layout details within the pattern catalogue.
