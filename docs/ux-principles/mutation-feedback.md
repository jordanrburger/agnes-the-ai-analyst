# mutation-feedback

**Status:** accepted

**Rule:** Every action a person triggers reports its outcome: success as a toast or a visible change in place, failure always as a readable message that names the next step — never a button that silently returns to its idle state.

**Applies to:** every action a person starts that changes something on the server: a form save, a row action, a toggle, a confirm in a dialog, a retry, a dismiss.

**Not for:** reads (a page or panel that fails to load shows its own error state), and changes the person did not start (a background refresh).

**Why:** A button that goes back to its idle state after a failed request reads as success, so the person moves on believing the change was saved; one that gives no sign of success leaves them clicking again. https://github.com/keboola/agnes-the-ai-analyst/issues/4126

**Enforcement:**

- spa: failure is structural. The one query client (`createQueryClient` in `web/src/api/queryClient.ts`, used by `web/src/main.tsx`) shows an error toast for every failed mutation that has no `onError` of its own, carrying the server's `detail` as-is and saying to try again or reload. A mutation that already shows its error in place sets `meta: { errorShownInline: true }` so the person does not get it twice. Test: `web/src/api/queryClient.test.ts`. Success is declared: a `useMutation` in routes and features sets `meta: { success: 'What happened.' }` (or a function of its result that returns the sentence), which the query client shows as a success toast behind the rollout switch `mutation_success_toast` (default off), or `meta: { success: { inPlace: true } }` when the page visibly changes (the row moves, the badge changes, the dialog closes onto the new state), or calls a success toast in its own `onSuccess` (an error or warning toast does not count). There is no generic success toast. Guard: `web/src/patterns/ux-mutation-feedback.test.ts` fails a `useMutation` that does none of these unless its file is a `debt` entry in `web/ux-exemptions.json` with a `count` of silent mutations that covers them; a new silent mutation in a listed file fails, and the total count only goes down.
- jinja: review only. When a Jinja page's action is touched, its failure path shows the server message and its success path a toast or a visible change.

**Known gaps:**

- An `onError` passed per call (`mutate(vars, { onError })`) is not visible to the default, so such a mutation without `meta` gets the default toast as well as its own message: shown twice, never silently.
- A mutation that sets `meta: { errorShownInline: true }` is trusted to render its error; nothing checks that it does.
- `{ inPlace: true }` is trusted: nothing checks that the page really changes.
- An `onSuccess` passed per call (`mutate(vars, { onSuccess })`) is not seen by the guard.
- 56 files with 75 mutations are `debt`: written before the guard, they declare nothing yet.
- While `mutation_success_toast` is off, a declared message is not shown; the guard still requires the declaration.
- The switch is read from the page's bootstrap, like `unsaved_changes_guard`: an open tab picks up a change on its next full page load, not on client-side navigation.
