# destructive-confirms

**Status:** accepted

**Rule:** An action that cannot be undone — delete, revoke, purge, rotate — asks first in a confirm dialog that names the object and says what is lost; an action the person can take back offers Undo in its toast instead.

**Applies to:** every action a person starts that removes or invalidates something on the server and cannot be put back by the same person in the same place: deleting a record, a file or a version, revoking a token, a grant or a budget, purging from trash, rotating a secret or a link, removing a member or a table from a package.

**Not for:** actions the person reverses in place (unpin, unmute, stop watching, an on/off toggle, removing a local copy that subscribing rebuilds), actions that already show Undo, cleanup the person did not start (a preview chat session, a half-created record rolled back after a failed setup), and removals that are part of a form the person saves (the form's own review is the confirmation).

**Why:** Delete, revoke and remove buttons fired at once on several pages (a spending budget, a table's data package, a data app's file) while their neighbours asked first, so a stray click lost data and the same kind of button behaved two ways.

**Enforcement:**

- spa: `ConfirmAction` (`web/src/patterns/ConfirmAction.tsx`) is the dialog; `FormPage`'s danger zone and `ConnectionCard`'s key removal confirm through it structurally. An API method is destructive when it sends a `DELETE` request or when its definition wraps the request in `irreversible(...)` (`web/src/api/errors.ts`, the same as `unwrap`) — the flag for a `POST` or `PATCH` that cannot be undone (revoke, rotate a secret or a link). Guard: `web/src/patterns/ux-destructive-confirms.test.ts` finds every destructive method in `routes/` and `features/` and checks each place a component (`.tsx`) calls or passes one: the call must be reached from a `ConfirmAction`'s `onConfirm`, directly or through the handler, mutation or prop it calls, unless the file uses `ConnectionCard` or a `FormPage` confirm, or is in `web/ux-exemptions.json` as `undo`, `reversible`, `internal` or `delegated` (the confirm lives in a component or hook it calls); the number of `debt` entries there only goes down.
- jinja: review only. When a Jinja page's destructive action is touched, it asks first through the page's confirm dialog with the object named.

**Known gaps:**

- A destructive `POST` or `PATCH` that is not wrapped in `irreversible` is review only; marking a method is part of reviewing it.
- The trace from `onConfirm` follows calls by name. A handler that shares a name with an unrelated one counts as reached; a method passed as a value is seen only on a receiver named `client` or `api` (or ending in `Client` or `Api`).
- A file with `ConnectionCard` or a `FormPage` confirm passes as a whole.
- A hook in a `.ts` file that wraps a destructive call is checked only through the components that import the API method directly; the components that call the hook are review only.
- Whether the dialog names the object and its consequence is review only.
