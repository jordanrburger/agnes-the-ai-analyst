### Fixed
- A table's profile now belongs to exactly one registered table. Deleting a table removes its own profile, including sample and top values, and no longer touches the profile of another table whose id equals the deleted table's name; a profile requested by table name is resolved through the registry.
