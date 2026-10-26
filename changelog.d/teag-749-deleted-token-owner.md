### Fixed
- **Admin → People → Tokens names a deleted owner as "Deleted user".** A token whose owner's
  account was deleted showed the owner's raw user id, which in Firefox pushed the page
  sideways; it now reads "Deleted user", with the id on hover, and searching for "Deleted user"
  or the deleted owner's user id finds those tokens. A long owner email now wraps inside its card
  instead of running past it. The Revoke confirmation names the owner the same way.
