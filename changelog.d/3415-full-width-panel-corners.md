### Fixed
- **Side panels and dialogs no longer show rounded corners at the screen edge on a phone.** A side panel that fills
  the screen (Comments, Decisions, the agent panel and the rest) has square corners and no frame, and keeps its rounded
  corners wherever it is narrower than the screen. A dialog such as Share keeps a small margin from the screen edge on
  a phone, so its rounded corners float clear of it, and Quick look on a phone no longer draws a line at the screen
  edge. A new UX principle, `full-bleed-square-corners`, records the rule.
