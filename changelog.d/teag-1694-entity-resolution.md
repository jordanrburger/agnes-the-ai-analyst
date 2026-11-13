### Added
- **The Knowledge Graph keeps one entity on one Node as documents are extracted.** With **Join new names
  to the Node they belong to** on, a name that is the same once legal forms and a trailing type word are
  dropped, or that shares an Identifying Attribute, joins its existing Node; a name match whose Identifying
  Attributes disagree, and anything less certain, becomes a review item. Matches join across collections under the default graph visibility mode, and only within
  the same collections when a node is visible only if all its documents are readable. With **Merge Nodes that turn out to be one
  entity** on, each extraction batch also merges existing Nodes the rules now match, up to 50 a batch, each
  undoable. Reviewed merges and separations are remembered by name, so re-extraction no longer undoes them.
  Ontologies mark Identifying Attributes with `identity` (`true`, `alias` or `person_name`). Both settings
  are off by default and need Postgres. See
  [Admin guide](/documentation/admin-guide#keep-one-entity-on-one-node-as-documents-are-extracted).
