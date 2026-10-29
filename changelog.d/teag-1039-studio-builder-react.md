### Internal

- The Studio builder (`/admin/studio/{domain}`) has a staged React head on `BuilderShell`; users still get the server-rendered page until it is flipped. `GET /api/studio/domains/{slug}` returns one builder's fields, chat profile and create endpoint for it.
