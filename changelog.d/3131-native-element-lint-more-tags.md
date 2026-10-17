### Internal
- **The design-system lint now also refuses a native `<a>`, `<label>`,
  `<details>`, `<kbd>` and `<hr>` in `web/src/features` and `web/src/routes`.**
  An in-app link is the router's `Link`, an external one the design-system
  `Link`; the 258 elements already there are frozen per file and tag in
  `web/design-system-baseline.json`, which only shrinks, so trading one native
  tag for another is refused too.
