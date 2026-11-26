### Fixed
- **A group can no longer be named like another group apart from letter case.**
  Creating or renaming a group to `ADMIN`, `everyone` or any name that differs
  from an existing group only by case is refused, on Access, in
  `agnes admin group`, for a group made from a directory unit and for the owned
  groups a service account creates. For an ordinary group the message names
  the group the new name collides with. Renaming a group now has the same 120-character
  limit as creating one. Groups that already collide by case, or already have
  a longer name, keep working; nothing is renamed.
