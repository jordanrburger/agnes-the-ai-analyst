### Internal
- The connection detail page (`/connections/{id}`) now has a React build on
  the `DetailPage` archetype, composed from the same read model as its
  server-rendered twin; it is not yet the default render (`spa: false`) and
  the Jinja page remains reachable at `/_legacy/connections/{id}`.
