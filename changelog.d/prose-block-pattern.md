### Internal
- **`ProseBlock` renders a Markdown block inside any React page through the
  one sanitiser.** The renderer behind the `ProseView` pattern is now exported
  on its own, so a `DetailPage` section (a plugin README, for instance) shows
  Markdown with the same headings, callouts, steps and raw-HTML escaping as
  the documentation pages, instead of a second Markdown path.
