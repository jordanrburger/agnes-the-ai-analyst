# Roles inside the app

Who may do what inside an app (approve, edit, see one unit's numbers) is decided
by the app, not by Agnes. Agnes decides who may open the app and tells the app
who is looking; the app maps that person to its own roles. Do not look for an
Agnes setting that creates roles for the app.

## What Agnes passes

Every proxied request carries `X-Agnes-Viewer`, an HS256 JWT signed with the
app's `AGNES_VIEWER_SECRET`. Verify it with `getViewer(req)` / `requireViewer`
from `server/agnesViewer.ts` in the scaffold (see `references/agnes-query.md`).
The viewer has:

- `sub`: the stable Agnes user id. Key your own records on it.
- `email`, `name`: for display and for matching a person to your own list.
- `groups`: the names of the Agnes groups the person is in (People/Access),
  possibly truncated; `groups_truncated` says so.

The assertion lives five minutes, so a change in Agnes reaches the app within
that time plus a short group cache.

## How to build roles

1. Keep a roles table in the app's own storage (an app table, see
   `references/app-tables.md`, or the app's own database): `email` or `sub`,
   `role`, and whatever scope the role has (a subunit, a cost centre).
2. Resolve the viewer to roles on the server, per request, from the verified
   viewer: `roles = rolesFor(viewer.sub)`. Never trust a role, group or email
   sent by the browser.
3. Map capabilities to roles in the app's code, for example
   `approver -> events.approve`. Check the capability on the server before every
   write, and filter rows by the role's scope in the query, not in the page.
4. When roles come from a third-party system (an HR tool, a finance system, a
   spreadsheet), sync them into the roles table from a scheduled job
   (`references/jobs.md`) using that system's credentials stored as app secrets.
   The job's container receives those secrets like the app's own, so Agnes
   passes them on but never uses them for the sync. An app table is
   append-only, so a role that disappears upstream is not deleted: write each
   sync as a full snapshot with a `synced_at` column and read the latest
   snapshot (`QUALIFY` as in `references/app-tables.md`), or keep the roles in
   the app's own database where rows can be removed.
5. Give the owner a screen to review who has which role, and treat a person
   with no role as read-only or as having no access, never as an admin.
6. Use `groups` only when the rule really is "members of this Agnes group", for
   example to let an Agnes group see the whole app. Match on the exact group
   name. The scaffold's `getViewer` does not expose `groups_truncated`, so a
   missing group may only be omitted by the cap of 200: add the field to the
   `Viewer` type in `server/agnesViewer.ts` and treat a truncated list as
   "unknown" rather than "not a member".

## What to tell the person

When an app has roles, say in the app's README and first screen which roles
exist, who assigns them and where, and that who may open the app at all is still
set in Agnes (share the app with people or groups there).
