### Fixed

- Deleting an Agnes group now removes its id from every SharePoint connection's site-group ACL map (`acl_site_group_map`), so a stale entry no longer blocks later map edits with `400 invalid_group_id`. ACL sync also skips an unknown Agnes group id with a warning instead of failing the run and skipping the remaining connections.
