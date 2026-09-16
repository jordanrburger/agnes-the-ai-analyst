### Fixed
- **/admin/tables can now unregister a table that is in a data package.** The
  row-actions menu and the bulk bar used to block "Unregister" for a packaged
  table on the false premise that it would leave the package pointing at a
  missing row — but `DELETE /api/admin/registry/{id}` already removes the
  table's package memberships and revokes its direct table grants atomically
  with the registry row. Unregister is now always available; the confirm dialog
  names what it takes down (removal from every data package that includes the
  table, and revocation of any direct access grants on it — named on the
  unpackaged path too) instead of hiding the action behind a disabled control.
