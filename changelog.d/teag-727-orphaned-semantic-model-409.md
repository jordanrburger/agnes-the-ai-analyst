### Fixed
- **Deleting or editing a semantic model whose source was removed now names detaching instead of a source
  that is gone.** The `409 source_owned` from `DELETE`, `PUT` and `POST /api/admin/semantic-models` and from
  `POST /api/semantic-models/apply` says the source no longer exists and points to
  `POST /api/admin/semantic-models/{model_id}/detach`; the detail carries `source_removed: true`, and
  `agnes admin semantic delete` prints the detach command without the "a sync would recreate it" hint.
