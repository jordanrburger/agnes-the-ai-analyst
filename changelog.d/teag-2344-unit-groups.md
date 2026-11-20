### Added
- **Unit groups.** An admin can create an access group from a unit in the directory: its members are the people in that unit (and, by default, every unit below it), and they follow the directory as it changes. Grant the group access like any other group, so "everyone in Sales may read X" is one setting. Members leave the group at once when they leave the company, people without an account join at their first sign-in, and an import that would empty a unit group, or take more than a quarter of its members, stops until you accept it. Behind the `unit_groups` switch, off by default.

### Fixed
- A person's card in People no longer says "Groups" twice.
