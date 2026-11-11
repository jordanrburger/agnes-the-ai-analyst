# disabled-says-why

**Status:** accepted

**Rule:** A disabled action says why it is disabled — missing input, missing permission, a state that blocks it, or an operation in progress — on hover and keyboard focus, or in words beside it.

**Applies to:** every button, icon button and menu item a person can see but not use: dialog submits, header and row actions, toolbar tools, pagers.

**Not for:** an action disabled only while its own request or another operation on the same screen runs (`disabled={save.isPending}`, `disabled={busy}`): the busy label or spinner is the reason. Form inputs (text fields, selects, checkboxes), which follow their form's state. Whether a permission-gated action is hidden or shown disabled with "Ask an admin" is not decided here; until it is, a disabled one says who can do it.

**Why:** A greyed-out button with no reason leaves a person guessing whether they lack permission, something is running, or input is missing. On 2026-11-02, 194 disabled actions in 135 files under `web/src/routes` and `web/src/features` gave no reason. https://github.com/keboola/agnes-the-ai-analyst/issues/4127

**Enforcement:**

- spa: the design system's `Button` takes `disabledReason`, which disables the button, keeps it focusable and shows the reason as a tooltip; `IconButton`, `ToolbarButton` and the feature wrappers named `*Button` pass it through. `disabled` stays for an operation in progress, everything else goes in `disabledReason`. Guard: `web/src/patterns/ux-disabled-says-why.test.ts` fails a `button`, `*Button` or menu `*.Item` in routes and features whose `disabled` is anything but an in-progress flag (a name such as `busy`, `saving`, `isPending`, or a comparison of one) and that has no `disabledReason` (a native `button` or a menu item may use `title`, which the browser shows on hover), and an action object (an object with a `label` and an `onClick`, `onSelect` or `href`, as `RowActions`, `OverflowMenu` and `BulkBar` take) whose `disabled` is the same and that has no `disabledReason` or `title`, unless its file is in `web/ux-exemptions.json`; the number of `debt` entries there only goes down, and it is zero.
- jinja: review only. When a Jinja page's disabled action is touched, give it a `title` or a visible line that says why.

**Known gaps:**

- An action object built somewhere the guard cannot see as one literal (a helper that returns `{ disabled }` without a `label`) is not checked. `EditableRows` cells are form inputs and follow the Not-for line.
- An in-progress flag is recognised by its name. A wrapper prop named like one (`pending`, `busy`) is trusted to mean that.
- A component whose name does not end in `Button` (a `Tool`, a `Choice`) is checked only through the `*Button` it renders.
