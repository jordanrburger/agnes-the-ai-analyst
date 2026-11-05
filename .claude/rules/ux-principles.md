---
paths: ["web/**", "app/web/**"]
---

# UX principles

Every UI change honours every accepted principle below. Read the entry for the
one your change touches: it names the surfaces it applies to and how each is
enforced. A page that must be exempt goes into `web/ux-exemptions.json` with a
reason, never silently. To add, change or retire a principle use the
`agnes-ux-principles` skill.

- [list-quick-filter](../../docs/ux-principles/list-quick-filter.md) — A collection a person scans for a record, or an option list they pick from, offers a quick filter once it can hold more than 6 items; the filter ignores case and diacritics and every whitespace-separated term must match.
- [empty-collection-hides-controls](../../docs/ux-principles/empty-collection-hides-controls.md) — A collection with no records at all shows only its empty state — what the collection holds and how to add the first record — with no search, filter, sort or display controls; when search or filters leave nothing, the controls stay so the person can widen them.
- [empty-state-next-step](../../docs/ux-principles/empty-state-next-step.md) — An empty collection says why it is empty and what to do next: "nothing here yet" offers the page's primary action (or explains who creates the records), "nothing matches" offers clearing the search and filters.
- [dates](../../docs/ux-principles/dates.md) — A point in time is shown relative ("5 minutes ago", "3 days ago") when it is less than 7 days old and as an absolute date in the viewer's locale and time zone otherwise, always with the local date and time to the minute, its zone named (an abbreviation or a UTC offset, as the locale gives it), and the UTC time beside it on hover (left out when the viewer's offset from UTC is zero at that moment); every absolute date uses the one format.
- [mutation-feedback](../../docs/ux-principles/mutation-feedback.md) — Every action a person triggers reports its outcome: success as a toast or a visible change in place, failure always as a readable message that names the next step — never a button that silently returns to its idle state.
- [one-meaning-one-word-one-mark](../../docs/ux-principles/one-meaning-one-word-one-mark.md) — A state is shown the same way everywhere: one meaning has one word and one mark. A state the shared vocabulary names (`statusWords.ts`: runs, agents, schedules) uses that word and mark; any other state uses the same word every other screen uses for it, and a page never invents a second word, colour or icon for a state that already has one.
- [exceptions-carry-marks](../../docs/ux-principles/exceptions-carry-marks.md) — In a collection, only the rows that need attention carry a mark; settled rows (healthy, done, default) stay quiet, so an exception is the first thing the eye finds.
- [a-clickable-row-is-a-row](../../docs/ux-principles/a-clickable-row-is-a-row.md) — A row or card that opens a record is built with the shared row or card-link pattern, never as a button or a hand-styled link, so it behaves, focuses and looks like every other row.
- [disabled-says-why](../../docs/ux-principles/disabled-says-why.md) — A disabled action says why it is disabled — missing input, missing permission, a state that blocks it, or an operation in progress — on hover and keyboard focus, or in words beside it.
- [copy-confirms](../../docs/ux-principles/copy-confirms.md) — Every copy to the clipboard confirms that it happened — a toast or the control changing to "Copied" — and when the browser blocks the clipboard, says so and offers another way to get the text; a copy never succeeds or fails silently.
- [destructive-confirms](../../docs/ux-principles/destructive-confirms.md) — An action that cannot be undone — delete, revoke, purge, rotate — asks first in a confirm dialog that names the object and says what is lost; an action the person can take back offers Undo in its toast instead.
- [plurals](../../docs/ux-principles/plurals.md) — A count shown with its word uses the word that agrees with the count ("1 table", "0 tables", "3 people") and writes the count in the viewer's locale; every count-and-word pair, and every word chosen by a count, comes from the one shared helper.
- [unsaved-changes](../../docs/ux-principles/unsaved-changes.md) — Work a person has typed into a form is never lost without asking: leaving the page, closing or reloading the browser tab, or dismissing the dialog or side panel it sits in (Escape, a click outside, its close button) while it holds unsaved changes asks first; an explicit Cancel, Discard or Save does not.
- [numbers](../../docs/ux-principles/numbers.md) — A number, a file size, a percent or an amount of money is written in the viewer's locale by the one shared formatter for its kind: grouped digits ("12,345"), sizes in binary units with at most one decimal ("1.5 MB"), percents with the locale's percent sign, money in its own currency with that currency's symbol.
- [loading-and-error-states](../../docs/ux-principles/loading-and-error-states.md) — While data loads, a page or a part of it shows the shared skeleton in its place; when it fails to load, it says so in words with a Try again that loads it again — never a blank area, a raw error string or a spinner of its own.
- [external-links-say-so](../../docs/ux-principles/external-links-say-so.md) — A link that opens another site or a new tab says so the same way everywhere: it carries the ↗ mark, tells a screen reader it opens a new tab, and never opens a new tab without it.
- [truncated-text-can-be-read](../../docs/ux-principles/truncated-text-can-be-read.md) — Text cut with an ellipsis can be read in full: its whole value shows when the pointer rests on it, and a person never has to guess what a shortened name, path or line says.
- [list-state-in-url](../../docs/ux-principles/list-state-in-url.md) — A list's search, filters, view and ordering live in the page address, so reloading, going Back or opening a copied link returns a person to the same list.
