### Internal
- Built a React port of the `/apps` data-apps list (`web/src/routes/apps.tsx`),
  matching the existing Jinja page's columns, badges and empty states. Its
  `web/spa-routes.json` entry stays `spa: false`, so the Jinja page keeps
  serving production; a `/_legacy/apps` mirror carries the pre-flip parity
  target.
