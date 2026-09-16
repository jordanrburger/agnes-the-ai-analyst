### Fixed
- **/admin/tables now shows why a packaged table can't be unregistered instead
  of hiding the action.** A table that is still in a data package cannot be
  unregistered (the server would leave the package pointing at a row that no
  longer exists), but the row-actions menu used to drop the "Unregister table…"
  item entirely for such a row — leaving an admin with no verb and no reason.
  The item now renders disabled with the reason in its tooltip, and clicking it
  explains that the table must be removed from every package first — the same
  treatment the bulk selection bar's Unregister button already gets.
