### Changed
- **The workflow designer is a flat panel pinned to the window.** On the right it
  is a full-height column from the tabs down that stays put while the page
  scrolls, and the diagram narrows beside it at its usual readable size. At the
  bottom it is a flat panel along the window edge, at most 40% of the window
  high by default and never leaving less than 320px above it, and the page keeps
  that room free so the whole diagram can be scrolled into view. A resize seam
  sits on its edge in both places. Floating and phone layouts are unchanged.
- **A conversation docked at the bottom looks the same on apps and workflows.**
  Its header runs the width of the panel, lined up with the page below it,
  and the resize handle sits on the panel's top border instead of a strip of
  its own.
- **Opening or hiding the workflow designer keeps your place on the page.** The
  diagram no longer redraws from scratch when the designer beside it changes
  its width, which used to send the page back to the top.
