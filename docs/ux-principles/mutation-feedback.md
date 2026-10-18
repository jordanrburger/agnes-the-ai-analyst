# mutation-feedback

**Status:** proposed

**Rule:** Every action a person triggers reports its outcome: success as a toast or a visible change in place, failure always as a readable message that names the next step — never a button that silently returns to its idle state.

**Applies to:** every action a person starts that changes something on the server: a form save, a row action, a toggle, a confirm in a dialog, a retry, a dismiss.

**Not for:** reads (a page or panel that fails to load shows its own error state), and changes the person did not start (a background refresh).

**Why:** A button that goes back to its idle state after a failed request reads as success, so the person moves on believing the change was saved; one that gives no sign of success leaves them clicking again. https://github.com/keboola/agnes-the-ai-analyst/issues/4126

**Enforcement:**

- spa: failure is structural. The one query client (`createQueryClient` in `web/src/api/queryClient.ts`, used by `web/src/main.tsx`) shows an error toast for every failed mutation that has no `onError` of its own, carrying the server's `detail` as-is and saying to try again or reload. A mutation that already shows its error in place sets `meta: { errorShownInline: true }` so the person does not get it twice. Test: `web/src/api/queryClient.test.ts`. Success is review only: a mutation's `onSuccess` either calls `toast` from `patterns/toast` or changes what the page shows (the row moves, the badge changes, the dialog closes onto the new state).
- jinja: review only. When a Jinja page's action is touched, its failure path shows the server message and its success path a toast or a visible change.

**Known gaps:**

- An `onError` passed per call (`mutate(vars, { onError })`) is not visible to the default, so such a mutation without `meta` gets the default toast as well as its own message: shown twice, never silently.
- A mutation that sets `meta: { errorShownInline: true }` is trusted to render its error; nothing checks that it does.
- Success feedback has no guard.
