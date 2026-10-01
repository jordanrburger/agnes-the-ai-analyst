### Internal
- Typed the six `/api/data-apps*` routes the `/apps` and `/apps/detail/{slug}`
  pages consume — list, detail, patch, deploy, stop, logs — with a
  `response_model` pinned by a new test, no wire-shape change. The list and
  detail routes additionally carry the app owner's `owner_email`, and the
  detail route its sharing `visibility`, both resolved server-side alongside
  the existing serializer rather than by a template-only lookup.
