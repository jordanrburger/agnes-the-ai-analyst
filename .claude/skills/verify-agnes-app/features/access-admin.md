# Access administration

An admin creates groups, puts people in them and grants each group the
resources it may use; `/admin/access` shows every group with its members and
grants, what one resource reaches and what one person ends up with.

## Sub-features

- `access-group` creates a group (CLI or the page's New group form).
- `access-member` adds a person to a group.
- `access-grant` grants a group a resource and revokes it.
- `access-page` shows the groups, their members and grants.

## How to get to it (user POV)

- `/admin/access` in the browser (Admin → Access); views `By group`,
  `By resource`, `By person`.
- `agnes admin add-user`, `agnes admin group …`, `agnes admin grant …`.
- `GET/POST /api/admin/groups`, `GET/POST /api/admin/grants`.

## Driving it with the browser pane and cli

Preconditions:

- `doctor: OK`. Seeded groups: `Admin`, `Everyone`,
  `Artifact live-data authors`. `cli admin grant resource-types` lists the
  grantable kinds and their id formats.

- **Person.** `cli admin add-user analyst@example.com --name "Verify Analyst"`
  prints `Created user: analyst@example.com (id: …)` and that no invitation
  was sent.
- **Group.** `cli admin group create verify-team` prints
  `Created group: verify-team (id=…)`.
- **Member.** `cli admin group add-member verify-team analyst@example.com`
  prints `Added analyst@example.com to verify-team`; `cli admin group members
  verify-team` lists it with `SOURCE admin`.
- **Grant.** `cli admin grant create verify-team marketplace_plugin agnes-builtin/agnes-operator`
  prints `Granted verify-team: marketplace_plugin/agnes-builtin/agnes-operator`;
  `cli admin grant list` shows the row, requirement `available`, assigned by
  `dev@localhost`.
- **Page.** Navigate to `http://127.0.0.1:9100/admin/access`; `get_page_text`
  lists `verify-team` with `1 member · 1 granted`. Clicking
  `generic "verify-team"` opens it (`?group=<id>`) with the plugin row
  `agnes-operator · Agnes Built-in` and its `Optional`, `Automatic` and
  `Revoke` buttons.
- **Group from the page.** Click `generic "New group"`, click
  `textbox "data-team"` (the name field, named by its placeholder), type
  `verify-web`, click `button "Create group"`. `find "verify-web"` returns
  `status "verify-web is ready — it is open below, with nothing granted yet."`;
  `cli admin group list` and `curl http://127.0.0.1:9100/api/admin/groups`
  list `verify-web`.

## Gotchas

- `cli.sh` passes its arguments through; a loop that stores a whole command
  in one zsh string sends it as a single word (`No such command 'admin group
  create verify-team'`). Pass the words separately.
- The page's `?group=` and `By person` views carry ids; the Browser pane shows
  them as `REDACTED` in the tab URL, so read ids from the CLI or REST.
- The signed-in user is always `dev@localhost`, an Admin; whether a non-admin
  sees a granted resource cannot be signed in as that person locally. Read it
  from `By person`, or `?preview=member` for what renders (not what is
  allowed).
