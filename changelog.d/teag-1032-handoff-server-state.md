### Internal

- **The page registry has a `server` state** for routes that stay server routes (D51). `/artifacts/handoff` uses it, so the SPA status table no longer counts it as a Jinja page.
