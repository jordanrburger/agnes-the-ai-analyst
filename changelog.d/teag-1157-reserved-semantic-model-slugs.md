### Fixed
- **A semantic model can no longer be named `new`.** `/semantic-layer/new` is
  the page for building a model, so a model with that name could not be opened
  from its page link. Applying or importing such a model now answers
  `422 slug_reserved`, and a source sync stores a newly imported one as
  `new-<stable id>`; a model a source already stores as `new` keeps its slug. The
  reserved names are the fixed pages under `/semantic-layer/`.
