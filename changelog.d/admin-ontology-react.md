### Changed

- `/admin/ontology` is now a React page: the draft's name and YAML import, the entity and relationship types, the document sample, the dry-run and the freeze summary are form sections, each saving the draft on its own submit, and "Save to semantic layer" in the header publishes it. The classic page stays reachable at `/_legacy/admin/ontology`.
- Editing an ontology draft's name or types after publishing it clears its "Saved as" status, on both heads, so the page no longer reports an edited draft as published.
