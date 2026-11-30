# errors-are-readable

**Status:** accepted

**Rule:** An error a person sees says what went wrong in plain words and what to do next; it never shows a raw server string, stack text or an HTTP code.

**Applies to:** every error the React app shows: toasts, notes, empty and failed states (`StateView`), alerts, field errors (`FormGroup.Error`) and the `error` text of dialogs and panels.

**Not for:** the raw error under a collapsed "Technical details" (`Note` `details`), which is there on purpose for the person who wants it (D30), and Jinja pages.

**Why:** An API error's `message` is whatever the server sent: a JSON object, `HTTP 500`, a validation list. Toasts moved onto `humanError` in agnes#6365; on 2026-11-05, 33 inline errors in 26 files still printed `error.message` into a note, a failed state or a dialog. TEAG-1454.

**Enforcement:**

- spa: `humanError(error)` in `web/src/api/errorMessages.ts` turns an error into a sentence (known error codes, validation messages, then a status-based fallback with the next step). ESLint `agnes/no-raw-error-text` (`web/eslint.config.js`) fails `.message` of `e`, `err`, `error`, `reason`, `cause` or `x.error` inside a `Note`, `StateView`, `Alert` or `FormGroup.Error`, or in an `error` / `errorMessage` prop, except under a `details` prop; the toast rule `rawErrorToast` already covers toasts. Guard: `web/src/patterns/ux-readable-errors.test.ts` runs the same check over routes and features against `web/ux-exemptions.json`; an exempted file is skipped by the lint rule, and the number of `debt` entries only goes down. It is zero.
- jinja: review only.

**Known gaps:**

- An error held in a variable of another name (`failure`, `problem`) or formatted before it reaches the surface (`String(error)`, `errorDetail(error)`) is not seen; review covers it.
- `humanError` reads known codes and validation lists; a free-text server detail is shown as sent, so a server message that is not a sentence still needs fixing at the endpoint.
