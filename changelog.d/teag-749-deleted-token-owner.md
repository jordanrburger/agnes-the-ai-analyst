### Fixed
- **Admin → People → Tokens names a deleted owner as "Deleted user".** A token whose owner's
  account was deleted showed the owner's raw user id; it now reads "Deleted user", with the id
  on hover, and searching for "Deleted user" finds those tokens. A long owner email now wraps
  inside its card instead of pushing the page sideways in Firefox. The Revoke confirmation
  names the owner the same way.
