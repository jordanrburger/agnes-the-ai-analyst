# Design system requests

Everything Agnes needs from `@keboola/design` that it does not ship today, in one
list. This file is the only place these live: a decision, PR or code exception
that works around a gap points here by its `DS-NN` id.

**Pinned version:** `@keboola/design` 17.2.0 (`web/package.json`). Every entry
was checked against 16.1.0 on 2026-10-30: the package's types and built
components, its changelog back to 13.1.3, and the rendered pages. The 17.0.0 and
17.1.0 changelogs were checked against the open entries on 2026-11-02, and the
17.2.0 changelog on 2026-11-03.

## How to use this list

- **Found a gap?** Add an entry in the same PR that works around it. Use the next
  free `DS-NN` id, never reuse one. Name the local workaround with its file and
  selector so it can be deleted later.
- **Building around one that is already here?** Add your page to its *Where* and
  your workaround to its *Workaround*.
- **Design system shipped it?** Set the status to `Shipped in <version>`, remove
  the workaround in the same PR, and keep the entry so the history stays.
- **Decided we don't need it?** Set the status to `Dropped` with one line saying why.

Statuses: `Open`, `Asked` (raised with the design system team, link it),
`Partly shipped in <version>` (say what is still missing), `Shipped in <version>`,
`Dropped`.

## Summary

| ID | Component | Ask | Status |
|---|---|---|---|
| DS-01 | Theme tokens | Hover, pressed, selected, scrim and disabled tokens | Shipped in 14.0.0 |
| DS-02 | Card | Its own corner radius token | Shipped in 14.0.0 |
| DS-03 | Touch targets | 44px hit areas on phones | Open |
| DS-04 | Inputs and Button | One focus ring | Partly shipped in 14.0.0 |
| DS-05 | Button `asChild` | Don't put `type` and `disabled` on a link | Open |
| DS-06 | Warning colour | A warning icon colour that isn't brown | Open |
| DS-07 | ToggleGroup | Visible active segment in dark mode | Open |
| DS-08 | Tabs | A small size | Open |
| DS-09 | Button | A quiet icon button for toolbars | Open |
| DS-10 | Button | An "on tint" variant for buttons on coloured notes | Open |
| DS-11 | AlertModal | Its Cancel follows the button rules | Open |
| DS-12 | Card | A themeable card shadow | Open |
| DS-13 | Button | An assistant variant for Ask Agnes | Open (on hold) |
| DS-14 | DropdownMenu | Item with a description line and a kind tile | Open |
| DS-15 | PromptInput | Resting frame and send button | Partly shipped in 16.0.0 |
| DS-16 | StatCard | Label and trend sizes | Open |
| DS-17 | AnswerActions | Extra actions between Copy and the thumbs | Shipped in 15.1.0 |
| DS-18 | AnswerActions | A quiet picked vote | Shipped in 16.1.0 |
| DS-19 | SourceChip | A calm verified state | Shipped in 16.1.0 |
| DS-20 | AnswerSources | A trailing slot on the Sources row | Shipped in 16.1.0 |
| DS-21 | InlineStepLabel, InlineStepGroup | A kind icon per step, a header without a status mark | Shipped in 16.1.0 |
| DS-22 | MessageBubble | A footer outside the fold, above the time | Shipped in 16.1.0 |
| DS-23 | Markdown | A mark that the answer is still being written | Shipped in 16.1.0 |
| DS-24 | AnswerActions, Clipboard | Report whether the copy succeeded | Shipped in 17.1.0 |
| DS-25 | AnswerActions | A comment that failed to send can be sent again | Shipped in 17.2.0 |
| DS-26 | Avatar | Initials on an identity tint, and a picture prop | Open |
| DS-28 | Fields | Fill, edge, padding and focus tokens for every field | Open |

---

### DS-01 Theme tokens for interaction states

- **Status:** Shipped in 14.0.0. `--hover`, `--hover-foreground`, `--pressed`,
  `--selected`, `--selected-foreground`, `--scrim` and `--disabled-opacity`.
  `--pressed` exists but no component paints it yet.
- **Problem:** one `accent` token means both hover and selected, so a hovered row
  looks selected. There are no pressed, scrim or disabled tokens.
- **Ask:** add `--hover`, `--pressed`, `--selected` and `--selected-foreground`,
  `--scrim` and `--disabled-opacity`, with defaults equal to today's values.
- **Where:** every React menu, select and table.
- **Workaround:** none since 2026-10-30. Agnes keeps its own `--ds-state-*`,
  `--ds-scrim` and `--ds-disabled-opacity` tokens (decision D21) and now hands
  them to the design system's tokens in the `:root` block of
  `app/web/static/css/design-tokens.css`, so a hovered menu item or table row no
  longer looks selected.
- **Source:** design-token foundation PR #4043, 2026-10-10.

### DS-02 Card corner radius

- **Status:** Shipped in 14.0.0 as `--radius-card` (and `--radius-popover`,
  `--radius-modal`, `--radius-sheet`, `--radius-toast`).
- **Problem:** `Card` uses `rounded-lg`, the same radius as controls, so a card
  can't have a corner of its own.
- **Ask:** `Card` uses a `rounded-card` token.
- **Where:** all cards.
- **Workaround:** none since 2026-10-30. The new look set a `--tw-radius-card`
  that no component read; it now sets `--radius-card: 16px` in
  `app/web/static/css/look-next.css`. It still sets `--radius-lg: 16px` there
  too, which rounds every `rounded-lg` control, not only cards. Jinja cards use
  `--ds-radius-card` (12px).
- **Source:** PR #4043, 2026-10-10.

### DS-03 Touch targets on phones

- **Status:** Open
- **Problem:** Button `sm` and `icon-sm`, `ButtonInline`, `Checkbox`,
  `DropdownMenu.Item`, small `Select` and small `ToggleGroup` give 16–36px
  targets on phones. A small `Select` also wraps its label onto two lines.
- **Ask:** under `(pointer: coarse)`, a 44px invisible hit area on buttons and
  checkboxes, a 44px minimum height for menu items and options, and a touch size
  for `ToggleGroup` that keeps the visual height.
- **Where:** `/agents`, `/inbox` and every toolbar on a phone.
- **Workaround:** the `@media (pointer: coarse)` block in
  `web/src/patterns/patterns.css` (`button[data-variant]::after`,
  `a[data-variant]::after`, `.pattern-hit::after`, which relies on the
  undocumented `data-variant` attribute) and
  `.list-pane-header__bar[data-phone] button` in `ListPaneHeader.css`.
  16.1.0 still sets `data-variant` on `Button`, so the workaround still works.
- **Source:** accessibility PR #4058, 2026-10-10.

### DS-04 One focus ring

- **Status:** Partly shipped in 14.0.0. Inputs and buttons now take their ring
  colour from the same `ring` token at 50%. The shapes still differ.
- **Problem:** `SearchInput` and `InputGroup` show a coloured 1px border plus a
  4px halo, buttons show a 2px ring. Side by side in a toolbar they don't match.
- **Ask:** one focus treatment, from one token pair, on every control.
- **Where:** list toolbars.
- **Workaround:** none, used as shipped.
- **Source:** PR #4058, 2026-10-10.

### DS-05 Button `asChild` on a link

- **Status:** Open
- **Problem:** `Button asChild` passes `type="button"` and `disabled` or
  `aria-disabled` onto the `<a>`, which is invalid HTML.
- **Ask:** drop `type` when `asChild` is set, as `ButtonInline` already does.
- **Where:** row actions and any link styled as a button.
- **Workaround:** `type={undefined}` in `web/src/patterns/RowActions.tsx`.
  Still needed in 16.1.0: `Button` passes `type` with `asChild`, `ButtonInline`
  does not.
- **Source:** PR #4058, 2026-10-10.

### DS-06 Warning icon colour

- **Status:** Open
- **Problem:** `--warning` (`#8a5210`) and the `amber-inverse` badge text
  (`#7a4900`) read as brown, so a warning icon looks like a different state.
- **Ask:** a separate `--warning-icon` around `#d47206` (3:1 on white), and align
  the badge with it.
- **Where:** notes, status marks, counts.
- **Workaround:** `--ds-accent-warn-icon` and `--warning` mapped to
  `--ds-accent-warn-ink` in `app/web/static/css/design-tokens.css`. 15.1.0 added
  `Badge color="warning"` and `"warning-subtle"`, which read the brand's
  `--warning`, so a badge can follow whatever Agnes sets; there is still no
  separate icon token.
- **Source:** PR #4058, 2026-10-10.

### DS-07 ToggleGroup active segment in dark mode

- **Status:** Open
- **Problem:** in dark mode the active segment's fill is almost the track's
  colour. Only the brighter label tells you which view is selected.
- **Ask:** a clearly distinct active segment, at least 3:1 non-text contrast
  against the track (WCAG 1.4.11).
- **Where:** `/agents` and `/inbox` list headers, dark theme.
- **Workaround:** none, used as shipped. The segment styles are unchanged since
  13.1.3 (dark active fill is `secondary`, no shadow).
- **Source:** list header rebuild, 2026-10-12.

### DS-08 Tabs small size

- **Status:** Open
- **Problem:** the underline `Tabs` has only `compact`, which is still about 49px
  tall with a 3px underline. Five views don't fit in a list pane at 1440px.
- **Ask:** `size="small"` with a 13–14px label, a row about 40px tall, 24px
  between labels, a 2px underline and an optional divider under the row.
- **Where:** list views; Agnes would then move its own tab strips onto it.
- **Workaround:** Agnes's own tabs: `SectionTabs.tsx` (`.tab-strip`,
  `.admin-tabs`), `ViewTabs.tsx`, `UrlTabs.tsx`.
- **Source:** list header rebuild, 2026-10-12.

### DS-09 Quiet icon button

- **Status:** Open
- **Problem:** an icon-only `invisible` button is full text colour at rest and
  brand blue on hover. Three of them beside a title carry as much weight as the
  title.
- **Ask:** a muted icon at rest and the text colour on hover, focus and while its
  menu is open, as a variant or a `tone="muted"` option, with the same hit area
  and focus ring.
- **Where:** list header actions (filter, display, new).
- **Workaround:** none, used as shipped.
- **Source:** list header rebuild, 2026-10-12.

### DS-10 Button on a tinted surface

- **Status:** Open
- **Problem:** `secondary` is a tint of the brand blue, and a tint on a red or
  amber note reads as mud. `outline` brings a border, which tinted surfaces don't
  wear.
- **Ask:** a named "on tint" button variant: white fill, no border.
- **Where:** the fix action in `Note`.
- **Workaround:** `.note__fix` in `web/src/patterns/patterns.css` (`@layer base`,
  borders removed) and `outline` allowed only in `patterns/Note.tsx` by the
  `agnes/button-variant` lint rule. Decision D30.
- **Source:** agent detail audit, 2026-10-11.

### DS-11 AlertModal Cancel

- **Status:** Open. Confirmed on 16.1.0: `AlertModal.Content` draws its own
  Cancel as an `outline` button and only takes `cancelLabel`.
- **Problem:** `AlertModal` renders its own Cancel, so it can't follow D23
  (Cancel is `invisible`).
- **Ask:** let the caller set the Cancel variant, or default it to `invisible`.
- **Where:** confirm dialogs.
- **Workaround:** none, left as shipped.
- **Source:** button system PR #4052, 2026-10-11.

### DS-12 Themeable card shadow

- **Status:** Open (low urgency)
- **Problem:** the `Card` shadow (`--shadow-sm` under Argo) can't be themed per
  instance.
- **Ask:** a card shadow token.
- **Where:** cards.
- **Workaround:** PR #4061 was closed without it. The new look sets
  `--shadow-sm: var(--ds-shadow-sm)` for the React app in
  `app/web/static/css/look-next.css`, which themes the card shadow along with
  every other `shadow-sm`.
- **Source:** surfaces PR #4061 (closed).

### DS-13 Assistant button for Ask Agnes

- **Status:** Open (on hold). The workaround below never reached main: the Ask
  Agnes popover branch was not merged. Today Ask Agnes is the Ask or search
  palette and a quiet `invisible` button with a sparkle (`AskAgnesButton`). Drop
  this entry if the record-header button is not coming back.
- **Problem:** Ask Agnes needs to read as "talk to the assistant", apart from the
  page's other actions. No `Button` variant carries the assistant colour.
- **Ask:** an `assistant` variant: assistant-soft fill, assistant ink, no border,
  a stronger tint on hover and while its popover is open, and on hover or
  keyboard focus a 1px beam of light travelling along the button's edge, its
  tail running through the Agnes brand colours (indigo, violet, teal) to a
  bright mint head with a tight glow and a wide soft halo under it, moving at
  an even pace around the edge, still under reduced motion.
- **Where:** the Ask Agnes button in record headers (catalog table, data package,
  recipe; classic Library, Library file and Memory pages).
- **Workaround:** `.ask-agnes`, the `.ask-agnes-glow` wrapper and the
  `.ask-agnes-fx-*` beam and glow layers in `web/src/patterns/patterns.css`
  (`@layer base` overrides on a `secondary` Button), `.detail-ask`,
  `.detail-ask-wrap` and `.detail-ask-fx-*` in
  `app/web/static/css/detail-page.css`. The glow colours are the
  `--ds-agnes-glow-*` tokens in `app/web/static/css/design-tokens.css`.
- **Source:** Ask Agnes popover, 2026-10-16.

### DS-14 Menu item with a description line and a kind tile

- **Status:** Open
- **Problem:** header "New" / "Add" menus need each option to say what it
  creates, on a second line under the label, led by the coloured kind tile the
  page uses for that kind. `DropdownMenu.ItemDescription` is a trailing,
  right-aligned note (shortcut style), and the item `icon` slot sizes a Lucide
  icon, not a 28px tile.
- **Ask:** a stacked item layout (label, muted description below, optional
  leading tile slot), and a focus state for link items that is clear without
  the app-wide focus ring.
- **Where:** `PrimaryActionButton` in `web/src/patterns/IndexPage.tsx`, used by
  the Library Add menu and the New menus on Data packages, Semantic layer,
  Apps and Artifacts.
- **Workaround:** `.page-action-menu`, `.page-action-menu__item`,
  `.page-action-menu__text`, `.page-action-menu__hint` in
  `web/src/patterns/patterns.css`; `a[role='menuitem'].page-action-menu__item:focus-visible`
  drops the global ring because hover moves focus onto link items.
- **Source:** Library Add menu PR (branch ek/library-add-menu).

### DS-15 PromptInput resting frame and send button

- **Status:** Partly shipped in 16.0.0. `sendIcon="arrow-up"` gives the upward
  arrow (React `/chat` uses it in the new look), and the send button already
  sits on the right as a circle. The gradient frame and the gradient send fill
  are still hard-coded.
- **Problem:** `PromptInput`'s resting frame is a hard-coded cyan→blue→violet
  gradient border (`tw:from-[#61E4FF] via-[#1F8FFF] to-[#7C5CFF]`,
  `bg-origin-border`) and its send button is a pale paper plane at the bottom
  left. The new look wants a calm white frame (hairline, soft shadow, 16px+
  radius), a soft 4px blue focus ring, and a round filled send button on the
  right that is grey while disabled. The gradient is meant for "Agnes is
  working" moments only.
- **Ask:** a resting variant without the gradient border, tokenised focus ring,
  and a send-button placement/fill option.
- **Where:** every `PromptInput` (BuilderShell, chat later).
- **Workaround:** the `form[class*="from-[#61E4FF]"]` rules in
  `app/web/static/css/look-next.css`, approved by the product owner 2026-10-21;
  remove when the DS ships it. The builder composers still show the paper
  plane. Home uses its own `AskBar` pattern
  (`web/src/patterns/AskBar.tsx`) instead of PromptInput.
- **Source:** Home dashboard, 2026-10-21.

### DS-16 StatCard label and trend sizes

- **Status:** Open. 16.1.0 still sets `tw:text-sm` on both.
- **Problem:** `StatCard.Label` and `StatCard.Trend` use fixed `tw:text-sm`
  classes, so the new look's 13/500 secondary label and 13px trend can't be
  reached through tokens without changing every DS component.
- **Ask:** size tokens (or a `size` prop) for StatCard's label and trend.
- **Where:** `KpiTiles` in `web/src/patterns/KpiCharts.tsx` (admin KPI tiles).
- **Workaround:** in the new look `KpiTiles` draws the `MetricCard` pattern
  (`web/src/patterns/MetricCard.tsx`) instead of StatCard, and only the classic
  look uses StatCard. The `.stat-card__label` / `.stat-card__trend` rules in
  `look-next.css` matched nothing and were removed on 2026-10-30. Home's number
  tiles are the `MetricTile` pattern.
- **Source:** Home dashboard, 2026-10-21.

### DS-17 AnswerActions: extra actions between Copy and the thumbs

- **Status:** Shipped in 15.1.0 (keboola/ui#9914). `AnswerActions extraActions`.
- **Problem:** the new-look action row reads Copy, Save as artifact, Make it an
  agent, then the thumbs: what you can do with the answer first, the rating
  last. `AnswerActions` draws its `actions` slot after the thumbs and Ask again
  (`inline`) or before Ask again and Copy (`split`), so the answer's own
  actions land at the end of the row, after the rating.
- **Ask:** a way to place extra actions right after Copy, for example an
  `actionsPlacement="after-copy"` option or a second slot.
- **Where:** `ChatAnswer` in `web/src/patterns/ChatAnswer.tsx` (React `/chat`
  will use it).
- **Workaround:** none. React `/chat` passes Pin to Home, Save as artifact and Make it an
  agent through `extraActions` in `web/src/features/chat/AnswerFooter.tsx`.
- **Source:** chat Answer component, 2026-10-23.

### DS-18 AnswerActions: a quiet picked vote

- **Status:** Shipped in 16.1.0 (keboola/ui#10009). `AnswerActions voteStyle="quiet"`.
- **Problem:** a picked thumb fills green (up) or red (down). In the new look a
  picked control takes the accent ink with no fill, the same as every other
  selected state, and a thumbs-down is feedback, not an error.
- **Ask:** a vote style that marks the picked thumb with the accent colour
  only, or a token for the picked colour that hosts can set.
- **Where:** `ChatAnswer` in `web/src/patterns/ChatAnswer.tsx`.
- **Workaround:** none. `AnswerFooter.tsx` passes `voteStyle="quiet"` in the new look.
- **Source:** chat Answer component, 2026-10-23.

### DS-19 SourceChip: a calm verified state

- **Status:** Shipped in 16.1.0 (keboola/ui#10010). `AnswerSources verifiedStyle="quiet"`.
- **Problem:** a `verified` chip is tinted green. In the new look a checked
  source is the calm, routine case and wears the plain chip; only `unverified`
  stands out (dashed, amber), so a row of sources does not read as a traffic
  light where nothing is neutral.
- **Ask:** let `verified` look like `neutral` (or add a host option for it),
  keeping the verdict in the accessible name as it is today.
- **Where:** `ChatAnswer` in `web/src/patterns/ChatAnswer.tsx`, React `/chat`'s
  `AnswerProvenance`.
- **Workaround:** none. `web/src/features/chat/AnswerProvenance.tsx` passes
  `verifiedStyle="quiet"` in the new look.
- **Source:** chat Answer component, 2026-10-23.

### DS-20 AnswerSources: a trailing slot on the Sources row

- **Status:** Shipped in 16.1.0 (keboola/ui#10011). `AnswerSources trailing`.
- **Problem:** the new look puts "How I got this" and "Assumptions" as quiet
  toggles at the end of the Sources row, after the chips and the "N
  unverified" flag. `AnswerSources` has only a `footnote` under the row.
- **Ask:** a `trailing` slot drawn at the end of the chip row.
- **Where:** `ChatAnswer` in `web/src/patterns/ChatAnswer.tsx`.
- **Workaround:** none. `AnswerProvenance.tsx` puts the toggles in `trailing` in the new look.
- **Source:** chat Answer component, 2026-10-23.

### DS-21 InlineStepLabel and InlineStepGroup: a kind icon per step

- **Status:** Shipped in 16.1.0 (keboola/ui#10012). `InlineStepLabel icon` and
  `InlineStepGroup statusMark={false}`.
- **Problem:** "How I got this" lists what the answer did: queried a table,
  read a definition, searched documents. In the new look each step leads with
  an icon for its kind (database, book, search, file), a search step lists the
  documents it found as buttons with a file icon, and a step that failed reads
  muted ("Didn't run" for a query, "Didn't work" otherwise). `InlineStepLabel` always leads with a
  status mark (a check, a red cross) and has no icon slot, and
  `InlineStepGroup`'s header always shows a status mark, which says nothing on
  a finished trail.
- **Ask:** an `icon` slot on `InlineStepLabel` that replaces the status mark
  (status still in the accessible name), a muted failed style, and an option
  to hide the status mark on `InlineStepGroup`'s header.
- **Where:** `ChatAnswer` in `web/src/patterns/ChatAnswer.tsx`.
- **Workaround:** none, and not adopted yet: React `/chat`'s steps
  (`web/src/features/chat/StepRow.tsx`, `StepRun.tsx`) still show the check and
  red cross.
- **Source:** chat Answer component, 2026-10-23.

### DS-22 MessageBubble: a footer outside the fold, above the time

- **Status:** Shipped in 16.1.0 (keboola/ui#10013). `MessageBubble footer`, and
  `collapseAfterPx={Number.POSITIVE_INFINITY}` while streaming keeps the body
  mounted.
- **Problem:** with `collapseAfterPx`, everything inside the bubble folds
  behind "Show more", including Sources and "How I got this". Only the answer
  text should fold; what it rested on stays visible. The only place outside
  the fold is `actions`, and with `timestamp="visible"` that sits in one row
  beside the time, so a Sources block can't go there.
- **Ask:** a `footer` slot drawn after the fold and above the time-and-actions
  row. Also keep the body mounted when `collapseAfterPx` goes from unset to a
  number: today the switch at the end of streaming wraps the body in a new
  element, so every block of the answer re-renders, diagrams redraw and a
  sorted table loses its order.
- **Where:** `ChatAnswer` in `web/src/patterns/ChatAnswer.tsx`.
- **Workaround:** none in the new look: `web/src/features/chat/AssistantMessage.tsx`
  passes Sources through `footer` and `AnswerFooter.tsx` hands the time to
  `AnswerActions`. The classic look keeps its `ChatAnswerActions` time row.
- **Source:** chat Answer component, 2026-10-23.

### DS-23 Markdown: a mark that the answer is still being written

- **Status:** Shipped in 16.1.0 (keboola/ui#10014). `Markdown.Block caret="writing"` and
  `caret="finishing"`.
- **Problem:** while an answer streams, the Jinja chat shows a blinking caret
  where the next words land, and "Finishing…" once the visible text is done
  but the turn is not. `Markdown` has nothing for this, so a pause in the
  stream looks like a finished answer.
- **Ask:** a streaming caret at the end of the last block (and a label variant
  for the finishing moment), static under reduced motion.
- **Where:** `ChatAnswer` in `web/src/patterns/ChatAnswer.tsx`.
- **Workaround:** none. `web/src/features/chat/AnswerMarkdown.tsx` sets the caret on
  the last block.
- **Source:** chat Answer component, 2026-10-23.

### DS-24 AnswerActions and Clipboard: report whether the copy succeeded

- **Status:** Shipped in 17.1.0 (keboola/ui#10082). `AnswerActions` calls
  `onCopy` once the answer is on the clipboard and `onCopyError` when the copy
  failed; `Clipboard` and `ClipboardButton` take `onCopied(copied)`.
- **Problem:** `onCopy` fired on every click, before the copy settled and even
  when it failed, so the chat said "Message copied" after a failed copy.
- **Ask:** tell the caller the outcome of the copy.
- **Where:** `AnswerFooter` in `web/src/features/chat/AnswerFooter.tsx`.
- **Workaround:** none. `AnswerFooter` shows "Message copied" from `onCopy` and
  "Couldn't copy to clipboard" from `onCopyError`, as the Jinja chat did.
- **Source:** safety finding 6, TEAG-1078, 2026-10-30.

### DS-25 AnswerActions: a comment that failed to send can be sent again

- **Status:** Shipped in 17.2.0 (keboola/ui#10132). `AnswerActions` forgets the
  comment when `onDownComment` throws or rejects, and rethrows the error to the
  global handler; resolving `false` does not count as a failure.
- **Problem:** `AnswerCommentInput` remembers a comment as sent before the send
  settles and skips the same text next time, so after "Couldn't send feedback."
  neither Enter nor blur resends it until it is edited.
- **Ask:** let `onDownComment` report a failed send, and forget the comment
  then.
- **Where:** `AnswerFooter` in `web/src/features/chat/AnswerFooter.tsx`.
- **Workaround:** none since 17.2.0. The chat's feedback sender shows "Couldn't
  send feedback." and rejects, so `onDownComment` rejects too; the rethrown
  error reaches only the diagnostics buffer of `client_diag.js`, not a toast.
- **Source:** safety finding 14, TEAG-1191 (#6302), 2026-11-01.

### DS-26 Avatar: initials on an identity tint, and a picture prop

- **Status:** Open.
- **Problem:** without a Gravatar, `Avatar` draws a generated cartoon face in
  five fixed blues (boring-avatars `beam`), so people look alike and the colours
  ignore the theme. It takes no `src`, so a sign-in profile photo can't be shown,
  and it can't draw initials.
- **Ask:** a fallback of initials (one letter under 20px, two from 20px) on a
  soft tint picked by hashing the email over a palette the app passes in, a
  `picture` prop that wins over Gravatar, and Gravatar requested with `d=404`
  so a missing one falls back instead of drawing a transparent image.
- **Where:** every person avatar: artifact cards, chat co-presence, channel
  messages, members and mentions, agent sharing, admin users, access and
  adoption, my activity, Library, the rail account menu, API tokens and the
  admin user header.
- **Workaround:** `PersonAvatar` in `web/src/patterns/PersonAvatar.tsx` draws
  the initials on a tint from the 10-hue identity palette agents use, shows
  the sign-in photo or Gravatar over them once it loads, and replaces `Avatar`
  in all of those places.
- **Source:** artifact cards design pass, 2026-11-11.

### DS-27 Fields, selects and secondary buttons on a tinted surface

- **Need:** fields, selects and secondary buttons that sit on a tinted (sunken)
  group read as the same grey as the group. `TextInput`, `Select` and
  `DateInput` paint `bg-muted` and `secondary` buttons paint `bg-primary/10`,
  and each component re-declares its colour tokens, so a parent can't
  re-scope `--muted`. A surface prop or a `data-surface="sunken"` context the
  components read would let them switch to the raised surface.
- **Where:** the artifact Settings sheet's grey groups; the same applies to
  every `SettingGroup` on a sunken surface.
- **Workaround:** `patterns.css` gives `[class~='tw:bg-muted']` and
  `[data-variant='secondary']` inside `.settings-sheet__pane .setting-group__rows`
  the card colour (white in light, the raised surface in dark). Since DS-28
  every field already takes the card fill everywhere, so this patch now only
  matters for secondary buttons and segmented tracks in the sheet.
- **Source:** artifact settings polish, 2026-11-13.

### DS-28 Field tokens: fill, edge, hover edge and focus halo

- **Need:** one place to set how every field looks. `TextInput`, `Textarea`,
  `Combobox`, `DateInput` (through `InputGroup`) and `Select` /
  `DateRangePicker` (through `overlayTriggerVariants`) hard-code `bg-muted`,
  `border-input`, `px-4` and a 4px `ring-ring/50`, and expose no `data-slot`,
  so a theme can only reach them by matching class names.
- **Ask:** field tokens the components read (`--field-bg`, `--field-border`,
  `--field-border-hover`, `--field-padding-x`, `--field-focus-ring`), defaulting
  to today's values, plus a `data-slot="field"` on both shells.
- **Where:** every field in Agnes.
- **Workaround:** `look-next.css` matches the shell by its `tw:bg-muted`,
  `tw:border-solid` and `tw:border-input` (or, in error and warning state,
  `tw:border-destructive` / `tw:border-warning-500`) classes and sets the card
  fill, an ink hairline, 12px padding (on the inner input and the addons for
  `InputGroup`) and a 3px halo (D77), skipping OTP slots. It stops applying
  silently if a design-system upgrade renames those classes, so check fields
  in the new look after each `@keboola/design` bump until this ships.
- **Source:** field refresh, 2026-11-13. It also covers fields on a sunken
  group, so no surface needs its own field patch.

### DS-29 A kind colour for spaces

- **Need:** spaces now read as folders in the Artifacts grid, but there is no
  colour of their own, so a space's folder thumbnail uses the Page colour and
  looks like one more document.
- **Ask:** a `space` entry in the kind palette (tint and ink, light and dark),
  next to page, sheet and app.
- **Where:** `FolderThumb` in the Artifacts grid, the folder icon in lists,
  pickers and the viewer's Contents panel.
- **Workaround:** `web/src/patterns/FolderThumb.css` sets
  `--sheet-tone: var(--ds-kind-page)`.
- **Source:** space folders, PR #7543, 2026-11-16.

### DS-30 Checkbox: an unchecked edge people can see

- **Need:** the unchecked `Checkbox` edge is about 1.25:1 against white, below
  the 3:1 that WCAG asks of a control's boundary, so the select box on cards
  and rows is hard to find.
- **Ask:** an unchecked border token that reaches 3:1 on card and page
  surfaces in both themes.
- **Where:** select boxes on Artifacts cards and rows, and every list with
  bulk selection.
- **Workaround:** none.
- **Source:** space folders, PR #7543, 2026-11-16.
