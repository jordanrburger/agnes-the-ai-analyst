### Changed

- Admin, Data packages draws data and memory with the shared kind colours, and the kind glyphs have dark-theme colours, so plugin, memory, skill and agent glyphs are readable on a dark background.
- Notes with a fix draw it as a white button with the other actions as text, a note can list several problems, and a neutral note is a quiet grey instead of a bordered box.
- Dialogs and pages that show a docked details panel now share one `SidePanel` (`docked`), which can carry section tabs, an action bar, a footer and a scrolling body, and opens as the usual sheet on a phone.

### Internal

- New shared patterns, each with stories and tests: `StatusMark` with one status vocabulary in `statusWords.ts` (`runStatus` maps a run), `ResourceChip` for references to other objects, `ListRow` for rows that open something, `ActivityList` (rows, table, compact and a `feed` layout grouped by period), `ActorHeader`, `SplitView` with `ListPaneHeader`, and the `moment.ts` formatter for times in lists and feeds. `SidePanel` gains `docked`, `tabs`, `bar`, `closeLabel`, `bodyRef` and `onBodyScroll`, and `SidePanelSection`.
- Ratchet tests reject a design system `Button` used as a list row and a status glyph import outside `web/src/patterns`; their baselines may only shrink.
- Decisions D29 to D37 and a "A detail page says each thing once" section in the frontend rules.
