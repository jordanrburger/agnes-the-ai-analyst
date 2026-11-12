# copy-confirms

**Status:** accepted

**Rule:** Every copy to the clipboard confirms that it happened — a toast or the control changing to "Copied" — and when the browser blocks the clipboard, says so and offers another way to get the text; a copy never succeeds or fails silently.

**Applies to:** every control that writes to the clipboard: copy buttons, "Copy link" in a row or ⋯ menu, copying a value that is created on click (a token), copying a generated text (a transcript, a rendered prompt), and a link copied after an action (publishing a file).

**Not for:** the browser's own copy (selecting text and pressing the shortcut), and reading the clipboard (paste), which reports its own failure where it is used.

**Why:** About 20 React files called `navigator.clipboard` or `copyToClipboard` directly: several menus copied a link with no message when the write failed, the settings export said "Copied" before the write finished, and two publish flows copied the link without telling anyone. `CopyValue` already confirmed and handled failure for one field; the rest reimplemented it, each a little differently.

**Enforcement:**

- spa: structure. `web/src/patterns/useCopy.ts` owns every clipboard write: `copyText` and `copyObtained` (a value that is still being created) toast the outcome and return whether it worked (a failure toast carries the text itself when it is short, such as a link from a menu, so it can be selected there), `useCopy` gives a control a `copied` state that resets, and `CopyValue` is built on them. A caller that confirms in place passes `copied: null`, and one that shows the failure in place passes `failed: null` and acts on the returned `false`. Lint: `web/eslint.config.js` refuses `navigator.clipboard` and `copyToClipboard` from `@keboola/design` everywhere in `web/src` outside `web/src/patterns/`. Test: `web/src/patterns/useCopy.test.tsx`.
- jinja: review only. A Jinja page that copies uses `window.appToast` for the confirmation and the failure.

**Known gaps:**

- Jinja pages and the scripts the Artifacts reader host injects are not checked.
- Nothing checks that a caller passing `failed: null` really shows the failure.
- `CopyField` from `@keboola/design` (inside `CopyValue`, and used directly in `AgentPrompt`, `WatchChannelDialog` and `EditorSetup`) confirms in place but has no failure callback; on a blocked clipboard its value stays on screen to select, but nothing says the copy failed.
