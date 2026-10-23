### Added
- **A new look, behind the `new_look` switch (#5321, off by default).** `off`: nobody
  gets it and `?look=next` does nothing. `preview`: a person opts in per browser with
  `?look=next` and back with `?look=current` (the choice is kept in local storage and in
  the `agnes_look` cookie, so the server paints the right look before first paint). `on`:
  everyone gets it, and `?look=current` still takes one browser back. The new look is a
  tinted shell with a raised content panel, a neutral ink palette with one accent, Inter
  for text and Manrope for headings (both served by Agnes, no third-party font
  requests), one type scale, floating surfaces for menus, drawers and dialogs, and a
  sidebar ordered by use (New chat and Search first, then Home, Inbox, Agents,
  Artifacts, Library and Plugins, then Chats) whose active item glides between rows.
  The admin rail draws a branch line from an open group to the current page. Today's
  look is unchanged.
- **The new look speaks the instance's brand colour.** With a brand primary set, links,
  selection, the AI gradient, the iridescent surface, the beam and the thinking orb take
  that colour and its neighbour hue. A grey, near-black, near-white or non-hex primary
  keeps the Agnes blue and violet.

### Changed
- **New look: every card that opens something shares one hover**, a soft accent-tinted
  shadow, a faint accent border and a 1px lift; reduced motion keeps cards flat. Tabs and
  option switches across the app, admin pages included, use one segmented control with a
  moving pill, and buttons are fully rounded.
- **The Help menu shows the short version** and wraps its build line instead of
  overflowing; the phone drawer's Chats heading matches the drawer.

### Internal
- Font sizes and weights across the stylesheets and pages read from type-scale tokens
  (`var(--fs-13, 13px)`); every fallback equals the old value, so today's look renders
  the same.
- **Motion kit** in `web/src/patterns/motion`: `AiBeam`, `Iridescence`, `ThinkingOrb`,
  `VoiceGlow` and `useAvatarLife`. Each effect shows only under `data-look="next"`,
  holds still under reduced motion, pauses in a hidden tab and loads its library on first
  use; `motion.css` gives Jinja pages the beam as a class. Direct imports of
  `thinking-orbs` and `voice-glow` outside the kit are lint errors.
- New shared patterns `Segmented`, `GlassIcon`, `KindTile`, `AskAgnesButton` and
  `titleText`, catalogued in the patterns README.
