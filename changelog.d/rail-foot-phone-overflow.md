### Fixed
- **Rail pages no longer scroll sideways on a phone.** At widths up to 1024px
  the rail's footer row (the "to your tools" link, the setup progress and the
  profile) neither shrank nor wrapped, so on a 375px screen it was ~495px wide
  and dragged `/chat` and every other rail page into a horizontal scroll. The
  footer now takes its own full-width line and wraps, and its labels truncate
  with an ellipsis instead of pushing past the edge.
