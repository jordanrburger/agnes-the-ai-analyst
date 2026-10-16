### Internal
- **The design-system lint now also refuses a native `<a>`, `<label>`,
  `<details>`, `<kbd>` and `<hr>` in `web/src/features` and `web/src/routes`.**
  An in-app link is the router's `Link`, an external one the design-system
  `Link`; the 268 elements already there are frozen per file in
  `web/design-system-baseline.json`, which only shrinks.
