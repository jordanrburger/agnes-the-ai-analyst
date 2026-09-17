### Fixed
- **A white-labelled instance no longer shows the vendor orb on the chat
  landing page when only a lockup is configured.** The hero's focal mark
  fell back to the built-in Agnes orb unless BOTH `instance.logo_svg` and
  `instance.logo_mark_svg` were set; an operator who configured a lockup
  but no separate monogram therefore opened their own landing page on
  somebody else's brand. It now falls back to the same derived-initial mark
  the rail's collapsed strip already shows for that case, at hero scale —
  the vendor orb only renders when neither key is configured.
