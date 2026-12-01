---
paths: ["web/src/routes/agents/**", "web/src/features/agent*/**", "web/src/features/chat/**", "web/src/features/chat-connections/**", "web/src/patterns/agents.css", "web/src/build-plugins/page-skeleton.ts", "app/web/spa.py"]
---

# The Agents page: the UI bar

`/agents` (the list, the conversation, the agent panel, and everything that
opens from them) went through 18 rounds of a UI/UX audit (TEAG-3063, PRs
#8658, #8661, #8664, #8665). Every round found the same few kinds of fault.
The rules below are those kinds. A new element follows them from the start, so
the page does not need another audit to get back to where it is. They add to
the [UX principles](ux-principles.md) and the
[frontend decisions](frontend-decisions.md) (D19, D29, D30, D31, D35, D37,
D38). They do not replace them.

Check a change with numbers, not by eye: element boxes, computed styles and a
filmstrip of a slow load. Do it in Chromium **and** WebKit, at the widths
below, in light and dark. [`agents-ui-audit`](../skills/agents-ui-audit/SKILL.md)
has the scripts and the full audit loop.

## Loading

1. **The layout is there from the first paint.** The server-rendered first
   paint, the router's pending state and the in-page loading states all draw
   the one `AgentsPageSkeleton`
   (`web/src/features/agents-list/skeletons.tsx`). It is already in the final
   columns: the narrow list, the conversation, and the docked panel when it
   will be open. Never show a page-wide skeleton that is later replaced by a skeleton
   per column.
   - Round 1 found three unrelated skeletons in a row before any content.
2. **A skeleton is built from the real components and has their measurements.**
   - It is built from the real components: `ListPaneHeader`, `ListRow`,
     `chat-thread-header` and the composer's slots. Not from blocks drawn by
     hand.
   - It remembers what changes its height. Today that is the number of list
     rows, whether the header has a meta line, and whether the panel is closed.
     The remembered values are kept in the `skeletons.tsx` storage keys and
     applied by `AGENTS_SHAPE_SCRIPT` before the first paint.
   - It follows every breakpoint and pointer rule the real layout has: the Back
     slot on a phone and the gaps of a coarse pointer.
   - Any gap between a skeleton line and the line that replaces it is a bug.
     Measure it with `scripts/first_paint.py`.
   - Rounds 2 and 4 found: 12 rows dropping to 5, a header 14px lower, a late
     meta line, and icons 8px off on touch.
3. **A region is shown once, when it is complete.**
   - It stays under its skeleton until everything that changes its layout has
     arrived. Then it is shown in one step.
   - The list waits for its final order (index, conversations, schedules).
   - The conversation waits for `useHistoryPaintedReport`: history, run cards,
     the approval level and live connection cards.
   - The panel waits for `usePanelSettled`: its queries and the schedules.
   - A new query whose answer moves something (a card, a line, a button that
     appears) joins its region's gate. It must never paint after the reveal.
   - A part the person has seen before may be drawn from what this browser
     remembers of it, instead of waiting for its query. The query then
     confirms it in the background (`revealHints.ts`). This covers the
     schedule line of the header, the Computer button, the approval level,
     whether a run card ends the transcript, and the live state of a
     connection card. The problems note waits for the schedules unless this
     browser last saw the agent, with its schedules loaded, without a note.
     Remember only ids, times, enums, flags and in-app link targets, never
     names or text. The first visit to an agent waits as before.
   - A fallback timer (`FIRST_PAINT_HOLD_MS`) is only a safety net, and the
     reveal must not depend on it.
   - Work for what is not on screen (warming other agents' conversations)
     starts after the reveal (`onRevealed`, `host.revealed`), never after a
     paint under the veil, so it does not compete with a request the reveal
     still waits for. The paint gate stays on the paint: the panel and the
     topics it releases are on screen too.
   - Rounds 1, 3, 4 and 13 found: a list that reshuffled, cards that popped in
     one by one, and a card swapped after the reveal.
4. **Switching between agents, or leaving one, shows no in-between frame.**
   - There is no blank pane, no flash of the skeleton, and no buttons from the
     agent just left.
   - Never put `transition: all` on anything whose visibility flips.
   - Rounds 3, 4 and 5 found buttons that stayed on top of the next
     conversation for 150ms.

## Alignment and spacing

5. **The columns share their lines.**
   - The titles of the list header and the conversation header are centred on
     the same y.
   - The first content of all three columns starts on the same y.
   - The headers may differ in box height, but their visible lines may not.
   - Within the conversation, the header, the transcript and the composer share
     one left and one right edge: the chat gutter.
   - A new header, card or banner takes these lines from the existing
     elements, never from its own padding.
   - Round 1 found 13px and 8px offsets between cards and columns.
6. **One kind of element looks the same in every variant.**
   - Every one-line run card has the same left edge, type size and weight, and
     height. That covers single, folded, quiet, waiting and covered cards.
   - A list row is the same height with or without its preview line.
   - Status marks sit on one centre line.
   - Hover never hides a mark and never cuts a preview to a new length.
   - A control inside text (a toggle, or a link in a meta line) is
     `ButtonInline`. Its padding is compensated so its text starts on the text
     edge.
   - Rounds 1 and 10 found a folded line that was 13px further in, set in
     12px/500 type, and 12px taller.

## Text

7. **Each fact is said once (D31).**
   - The note explains a problem together with its fix. A run card that the
     note covers becomes one quiet line (`Covered` in `RunCard.tsx`).
   - A failed run's detail shows one status line and one note. A headline that
     only rephrases the failure is not shown.
   - Before you add a message, check whether the meta line, the note or a card
     already says it.
   - Rounds 1 and 9 found the same problem said four or five times, with two
     buttons for one action.
8. **Text wraps. It never pushes the layout sideways or out of its box.**
   - No `nowrap` on text that can be long.
   - No height cap inherited from a design-system button: set
     `max-height: none` when the text wraps.
   - A separator never starts a wrapped line (`SplitMeta`).
   - A wrapped control keeps a rectangular focus ring and hover wash with a 6px
     radius. A pill radius cuts through the letters.
   - Nothing in the transcript scrolls sideways at any width from 320 to 1920px,
     except a table or code block, which scrolls inside its own box.
   - A layout that measures itself must not change what it measured. A
     `data-wrapped` that triggers its own re-wrap flickers every frame.
   - Rounds 2, 5, 10 and 11 found: a toggle cut off on phones, text running out
     of a 32px button, and a status line flipping between layouts forever.
9. **Cut text can be read in full, on touch too**
   ([truncated-text-can-be-read](../../docs/ux-principles/truncated-text-can-be-read.md)).
   A `title` that is set only on `pointerenter` does not exist on a phone.
10. **A preview of Markdown is plain text from parsed tokens**
    (`plainPreview.ts`, the marked lexer), never from a regex over characters.
    A regex loses placeholders, wildcards and checkboxes (security playbook
    §16).

## Phones, tablets and touch

11. **The breakpoints are fixed.**
    - From 940px the page splits into columns.
    - The panel docks from `PANEL_DOCK_QUERY_NEXT`, which is 1440px with the
      new look (`PANEL_DOCK_QUERY`, 1280px, otherwise). Below that it opens as
      a `SidePanel` sheet with its own history step: Back closes the sheet and
      leaves the conversation open.
    - On a phone the conversation gets the whole screen, and Back sits in its
      header row on the title's left edge.
    - In phone landscape the composer stays above the fold.
    - The composer is not focused on touch, because that opens the keyboard.
    - Round 1 found a 400px conversation at exactly 1280px, and a composer
      below the fold.
12. **Touch targets are at least 44px, and the hit area adds no layout.**
    - The coarse-pointer hit-area rules in `patterns.css` and `agents.css`
      enlarge the target. They must not move what is floating or positioned.
      `.chat-jump-latest` is excluded because `position: relative` turned the
      "Latest" pill into a full-width bar.
    - The hit area must not be lost to `overflow: hidden` on a parent.
    - A new control gets a hit area through those rules, not through its own
      padding.
    - Rounds 1 to 4 and 15 found these faults.

## Scrolling and focus

13. **A conversation opens at its latest message, in every engine.**
    - `useStickToBottom` pins it while the conversation opens and gives way to
      any sign of the person: pointer, key, wheel, touch, or keyboard focus.
    - A scroll that code starts (a run link, a decision card) calls
      `announceScroll(node)` before `scrollIntoView`.
    - Never fight a scroll the person makes.
    - WebKit clamps the scroll while a lazy code highlight collapses a `<pre>`.
      Chromium does not, so test the opening position in WebKit.
    - Round 14 found it 388 to 420px above the bottom in WebKit.
14. **Focus shows for the keyboard and is never cut.**
    - The focus ring appears when focus arrives from the keyboard. A click or a
      tap shows none.
    - No `overflow`, mask, sticky edge or classic scrollbar cuts the ring. The
      transcript draws its ring on the frame's `::after`.
    - A scroll region is a tab stop only while it can scroll.
    - Keys scroll what was clicked: the transcript is focusable for this reason.
    - Rounds 6, 7, 11, 16 and 17 found these faults.

## Before a change ships

Record a filmstrip of a cold, throttled load of `/agents` and of
`/agents?open=<agent>`, and look at every frame. Measure the boxes the change
touches at these sizes:

- 1920×1080, 1440×900, 1280×800, 1100×800, 960×700 and 900×1200;
- iPad Pro 11 in portrait and landscape, and iPad Mini;
- iPhone 15 Pro in portrait and landscape, and a 360px Android phone.

Do this in Chromium and WebKit, in light and dark. Use an account with every
state seeded: failed, needs you, running, draft, a long name, shared, and
folded failures (`agents-ui-audit/scripts/seed.sh`). A visible change that
cannot pass this is not done.

## Already decided: do not reopen without a new reason

- The note keeps its × slot reserved, so its text does not reflow on hover
  (D30).
- The list header and the conversation header differ in box height, while
  their titles and first lines align (rule 5).
- Message typography, the composer's inner sizes and Markdown tables come from
  the shared chat renderer, which the Chats page uses too. They are outside
  this page's scope.
- "Mon 8:03 AM" under "Last week" is D35.
- A server headline cut at 140 characters inside bold text keeps its `**` in
  the preview. Fixing that means changing how the server stores headlines.
