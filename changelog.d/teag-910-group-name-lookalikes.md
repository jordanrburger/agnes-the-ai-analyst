### Fixed
- **A group can no longer be named like another group apart from letter case.**
  Creating or renaming a group to `ADMIN`, `everyone` or any name that differs
  from an existing group only by case is refused with a message naming the
  group it collides with, on Access, in `agnes admin group` and for the owned
  groups a service account creates. Renaming a group now has the same
  120-character limit as creating one. Groups that already collide by case, or
  already have a longer name, keep working; nothing is renamed.
