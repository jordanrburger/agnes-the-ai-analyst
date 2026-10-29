### Internal

- The Artifact detail page (`/artifacts/{id}`) has a staged React head (slice 1 of 4: header and ⋯ menu, Who sees what, My labels, Summary and tags, Version history with Compare); users still get the server-rendered page. `GET /api/artifacts/{id}/page-context` returns what the page shows beyond the artifact itself.
