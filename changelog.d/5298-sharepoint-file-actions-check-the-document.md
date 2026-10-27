### Fixed
- With `sharepoint.read_model: document`, moving, deleting, re-ingesting or uploading over a single collection file now answers 404 for a SharePoint document the caller cannot read, and changes nothing. Before, anyone with the collection grant who knew the file's id or path could do it. The `collection` read model and the admin bypass behave as before.
