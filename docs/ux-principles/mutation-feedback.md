# mutation-feedback

**Status:** accepted

**Rule:** Every action a person triggers reports its outcome: success as a toast or a visible change in place, failure always as a readable message that names the next step — never a button that silently returns to its idle state.

**Applies to:** every action a person starts that changes something on the server: a form save, a row action, a toggle, a confirm in a dialog, a retry, a dismiss.

**Not for:** reads (a page or panel that fails to load shows its own error state), and changes the person did not start (a background refresh).

**Why:** A button that goes back to its idle state after a failed request reads as success, so the person moves on believing the change was saved; one that gives no sign of success leaves them clicking again. https://github.com/keboola/agnes-the-ai-analyst/issues/4126

**Enforcement:**

- spa: failure is structural. The one query client (`createQueryClient` in `web/src/api/queryClient.ts`, used by `web/src/main.tsx`) shows an error toast for every failed mutation that has no `onError` of its own, carrying the server's `detail` as-is and saying to try again or reload. A mutation that already shows its error in place sets `meta: { errorShownInline: true }` so the person does not get it twice. Test: `web/src/api/queryClient.test.ts`. Success is declared: a `useMutation` in routes and features sets `meta: { success: 'What happened.' }` (or a function of its result that returns the sentence), which the query client shows as a success toast, or `meta: { success: { inPlace: true } }` when the page visibly changes (the row moves, the badge changes, the dialog closes onto the new state), or calls a success toast in its own `onSuccess` (an error or warning toast does not count). There is no generic success toast. Guard: `web/src/patterns/ux-mutation-feedback.test.ts` fails a `useMutation` that does none of these unless its file is a `debt` entry in `web/ux-exemptions.json` with a `count` of silent mutations that covers them. The debt ceiling is 0: no file is listed, and a new silent mutation fails. The same guard fails a success message that does not say what was saved: exactly "Saved", "Saved.", "Changes saved." or "Updated." (trimmed, case-sensitive) in `meta.success`, a success toast (`toast(…, 'success')`, `toast.success(…)`, `flashToast(…)`), a message set with `ok: true` or by a `set…Message` call that is not an error or warning, a string returned from a save helper (named `save…`, `onSave`, `commit…`, `submit…`, or ending in `Text`, `Toast`, `Copy` or `Message`), or one passed to a `save…`/`saved` call. Name it instead: "Runtime settings saved.", keeping any consequence clause ("Agent saved. Everyone it's shared with sees the change right away."). An inline autosave status ("Saving…" → "Saved" next to what changed), a step label or a column header is not a success message and is not checked.
- jinja: review only. When a Jinja page's action is touched, its failure path shows the server message and its success path a toast or a visible change.

**Known gaps:**

- An `onError` passed per call (`mutate(vars, { onError })`) is not visible to the default, so such a mutation without `meta` gets the default toast as well as its own message: shown twice, never silently.
- A mutation that sets `meta: { errorShownInline: true }` is trusted to render its error; nothing checks that it does.
- `{ inPlace: true }` is trusted: nothing checks that the page really changes. A mutation whose `onSuccess` hands the result to a callback that raises the toast (a dialog's `onDone`) is also declared `inPlace`, since the guard cannot see the toast through the callback.
- An `onSuccess` passed per call (`mutate(vars, { onSuccess })`) is not seen by the guard.
- The bare-success check sees only literal text in those places: text passed through a variable or a parameter of a shared helper (`useArtifactSave(api, id, savedText)`) is not checked, nor a vague wording outside the four strings ("Done.", "Changes saved" without the full stop).
- A toast raised just before a full page load (`window.location.assign`) is lost; such a mutation raises `flashToast` instead, which the next page shows.
