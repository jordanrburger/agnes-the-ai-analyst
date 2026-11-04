# unsaved-changes

**Status:** accepted

**Rule:** Work a person has typed into a form is never lost without asking: leaving the page, closing or reloading the browser tab, or dismissing the dialog or side panel it sits in (Escape, a click outside, its close button) while it holds unsaved changes asks first; an explicit Cancel, Discard or Save does not.

**Applies to:** form pages, builders, dialogs, side panels and step-by-step panels where a person types text: names, descriptions, prompts, configuration, replies. A step-by-step panel past its first step counts as changed even before anything is typed on the current step.

**Not for:** a search box or a filter (a query is not a draft), a form that is only a button (Log out, Link my Slack), one short line that is retyped in a second (an email to add, a topic title), a checkbox, toggle or picker on its own (it changes nothing until saved, and choosing again is one click), and a dialog closed by the page itself after a save. Leaving through the form's own Cancel, Discard or Save is deliberate and never asks.

**Why:** On 2026-11-03, `FormPage` and `BuilderShell` asked before leaving (`LeaveGuard`) but dialogs, side panels and hand-built forms did not: pressing Escape or clicking beside a half-filled dialog threw the input away without a word, and so did closing the tab. https://github.com/keboola/agnes-the-ai-analyst/issues/6371

**Enforcement:**

- spa: structure. `FormPage` (and `useFormSections`) and `BuilderShell` render `LeaveGuard`, which blocks a router navigation and asks before the tab closes while a section is dirty. `DialogShell` and `SidePanel` (and so `PanelSteps`, `ConfirmAction`) mark themselves changed on the first text typed into them (`input` events from a text field, text area or editable region, not a search box, checkbox or radio), take an explicit `dirty` prop for anything else, and while changed ask "Discard unsaved changes?" before Escape, a click outside or the close button dismisses them and before the tab closes; a click in the footer or a form submit counts as deliberate and clears the typed state. Behind the rollout switch `unsaved_changes_guard` (default off) for dialogs and side panels. Guard: `web/src/patterns/ux-unsaved-changes.test.ts` fails a hand-built `<form onSubmit>` in routes and features that sits outside those patterns in its own file and whose file renders no `LeaveGuard` (or calls `useBlocker` or `useFormSections`), unless its file calls `hostedIn('SidePanel')` (or another of those patterns; `web/src/patterns/leaveGuard.tsx`) at its top level because the form renders inside that pattern from another file, or is in `web/ux-exemptions.json` as `not-a-draft` (search, filter, one short line, a single button) or `debt`; the number of `debt` entries only goes down, and it is zero. A form on a page whose own edits change the URL (a saved-view editor whose filters live in the query) renders `<LeaveGuard dirty samePage />`, which lets navigation within the same path through.
- jinja: review only. A Jinja form with more than one line of typed input warns with `beforeunload` while it holds changes.

**Known gaps:**

- A dialog or side panel does not block a router navigation (a Back press) while it is open, only its own dismissal and closing the tab; a page that navigates after a save would otherwise be blocked by its own dialog.
- A control that changes its value without an `input` event (a design-system select, a date picker, a drag and drop) does not mark a dialog or panel changed; its page passes `dirty`.
- A save that fails after its footer button was clicked leaves the typed state cleared until the next keystroke.
- The guard reads one file at a time, so it trusts a file's `hostedIn(...)` marker without checking that the form really renders inside that pattern.
- `LeaveGuard` guards navigation and closing the tab, not an inline form's own Escape; an inline editor that closes on Escape asks itself (the saved-view editor does).
