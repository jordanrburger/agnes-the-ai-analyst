# destructive-confirms

**Status:** proposed

**Rule:** An action that cannot be undone — delete, revoke, purge, rotate — asks first in a confirm dialog that names the object and says what is lost; an action the person can take back offers Undo in its toast instead.

**Applies to:** every action a person starts that removes or invalidates something on the server and cannot be put back by the same person in the same place: deleting a record, a file or a version, revoking a token, a grant or a budget, purging from trash, rotating a secret or a link, removing a member or a table from a package.

**Not for:** actions the person reverses in place (unpin, unmute, stop watching, an on/off toggle, removing a local copy that subscribing rebuilds), actions that already show Undo, cleanup the person did not start (a preview chat session, a half-created record rolled back after a failed setup), and removals that are part of a form the person saves (the form's own review is the confirmation).

**Why:** Delete, revoke and remove buttons fired at once on several pages (a spending budget, a table's data package, a data app's file) while their neighbours asked first, so a stray click lost data and the same kind of button behaved two ways.

**Enforcement:**

- spa: `ConfirmAction` (`web/src/patterns/ConfirmAction.tsx`) is the dialog; `FormPage`'s danger zone and `ConnectionCard`'s key removal confirm through it structurally. Guard: `web/src/patterns/ux-destructive-confirms.test.ts` finds every method in `routes/` and `features/` that sends a `DELETE` request, and fails a component (`.tsx`) that calls one without `ConfirmAction`, `ConnectionCard` or a `FormPage` confirm unless its file is in `web/ux-exemptions.json` as `undo`, `reversible`, `internal` or `delegated` (the confirm lives in a component or hook it calls); the number of `debt` entries there only goes down.
- jinja: review only. When a Jinja page's destructive action is touched, it asks first through the page's confirm dialog with the object named.

**Known gaps:**

- The guard is file-level: a component with one `ConfirmAction` passes even if a second destructive action in it fires at once.
- Destructive actions sent as `POST` or `PATCH` (purge, rotate, kill a run) are review only; the guard sees only `DELETE`.
- A hook in a `.ts` file that wraps a destructive call is checked only through the components that import the API method directly; the components that call the hook are review only.
- Whether the dialog names the object and its consequence is review only.
