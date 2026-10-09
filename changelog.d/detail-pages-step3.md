### Changed
- **More detail pages follow the shared detail page layout.** The admin data
  package, connection and semantic layer object pages now show their type, one
  status badge (Draft / Coming soon / Live; the sign-in state; Read-only or
  Detached), a fact band and the page's actions in the header, with reference
  facts in an open side column. The admin package page's "Edit package" and
  "Open analyst page" moved into the header; a connection's "Sign in" is the
  header's main action, its subtitle says what happens until you sign in, and a
  warning explains tools your agents are not allowed to write with.
- **Recipes show who owns them and when they last changed**, and a recipe without
  SQL says so instead of offering "Adapt with Agnes" with nothing to adapt.
- On the analyst page, a data package with no tables no longer shows a fact band
  of "Tables 0" or offers "Ask Agnes"; a table's "Shape of the data" is an open list, its
  identifier moved to the side column, and a table without column details says
  why. The fact band only appears when it holds at least two facts.
- Admin pages sit 32px from the sidebar and the window edge (16px on phones), the
  same gutter as every other page, instead of 16px.
- A person's admin page drops the hairline under its header and leaves room
  before the first group; its group labels and the Account page's "Your account"
  label are sentence case.
- An action inside a note is a text link instead of a button, across Agnes, and
  sits under the note's text on phones.
- Back links name their destination: "CRM in Admin", "Conversation", "All data
  packages", "Everyone access", "Dana's access preview".
- Status badges keep a package's or recipe's real lifecycle: Draft, Coming soon,
  Proof of concept or Live.

### Added
- `GET /api/recipes/{slug}/detail` returns `owner` (a name, or an email when the
  person has no Agnes account) and `updated_at`.

### Internal
- The React MCP source, store submission and data app detail pages (not yet
  served) follow the detail page contract, so every React detail page now uses
  the header's status, action and menu slots; the guard test's allowlist is
  empty.
