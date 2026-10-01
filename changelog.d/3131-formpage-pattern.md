### Internal
- **The React frontend gains a `FormPage` archetype** for settings and edit
  pages: declarative sections of text, number, multiline and toggle fields,
  each saved on its own, server field errors mapped onto their fields, a
  leave warning while a section has unsaved changes, and a confirmed danger
  zone. `/me/memory-mining` is built on it and ships in the bundle, still
  served by its Jinja page (`spa: false`) until it is flipped; the Jinja page
  is also reachable at `/_legacy/me/memory-mining`. The memory-mining consent
  endpoints now declare their response shape in the OpenAPI document.
