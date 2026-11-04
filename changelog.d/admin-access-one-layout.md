### Fixed
- **Admin → Access keeps one layout across its tabs.** By group, By resource and By person share the same title, description and tab row, so switching tabs no longer moves them. On By group the group's details scroll on their own instead of scrolling the whole page and the group list away.
- **Artifacts granted to a group show their titles on Access, not their ids.** `/api/admin/access-overview` now carries `grant_names` for granted things whose type the page does not offer.

### Added
- **Admin → Access → By person** is back: search for a person, see the groups they are in and everything those groups let them use, and open Agnes read-only as them with **View as them**. Exiting returns to the same person. Old `?lens=simulate`, `?by=person` and `?user=` links now land here instead of on People.
