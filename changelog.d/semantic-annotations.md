### Added
- **Admins can add a caveat to, or correct, a semantic model that a sync source owns, without detaching it.**
  `agnes admin semantic findings submit` (`POST /api/admin/semantic-findings`) opens a proposal in the memory
  review queue (`agnes admin memory proposals list --target semantic_model`), and approving it with a
  verification note applies it as a semantic annotation. The source's document is never edited: every reader of
  the model receives the effective document, the source's document with its annotations applied (the YAML
  export, search, semantic-layer context, `semantic_model_get`, `agnes pull`, CLAUDE.md and the semantic-layer
  pages, then projected metric and column descriptions at the next sync; a glossary-term correction reaches only
  the model's readers, never the flat glossary). Context entries list
  caveats under `caveats`, and the export's `content_hash` changes with the annotations. Admins can read the
  stored document with `agnes semantic-model export --layer source`, list annotations with `agnes admin semantic
  annotations list|show`, and anyone who can read a model sees its annotations with `agnes semantic-model
  annotations <slug>`. A sync never deletes an annotation; when the source's text under one changes it is
  suspended, and when its object disappears it is orphaned. A text that states a count that goes stale is
  refused. Off by default behind the `semantic_annotations` switch (`semantic_layer.annotations_enabled`,
  editable in `/admin/server-config`, no restart); Postgres-only. See `docs/semantic-layer.md`.
