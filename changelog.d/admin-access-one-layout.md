### Fixed
- **Admin → Access keeps one layout across its tabs.** By group, By resource and By person share the same title, description and tab row, so switching tabs no longer moves them. By group and By person are a list beside the open group or person; each side scrolls on its own, a newly opened record starts at its top, and on a phone the list is part of the page instead of a box that scrolls inside it.
- **By resource reads as one table.** One header per kind of thing (Collections, Data packages, …) instead of two look-alike levels, column labels once at the top, and each kind's description on hover instead of a cut-off line in every header.
- **Artifacts granted to a group show their titles on Access, not their ids.** `/api/admin/access-overview` now carries `grant_names` for granted things whose type the page does not offer.
- **Viewing as someone no longer hides the top of the page under the read-only banner**, and the banner names the person instead of showing their email.
- **Tables at the bottom of a card follow the card's rounded corners** instead of painting square over them.
- **Deleting a group can no longer fire twice** on a quick double click, and Enter in the new-group name creates the group.
- The tier column on Access is called **How they get it** and explains Optional and Automatic on hover.

### Added
- **Admin → Access → By person** is back: search for a person, see the groups they are in and everything those groups let them use, and open Agnes read-only as them with **View as them**. Exiting returns to the same person. Old `?lens=simulate`, `?by=person` and `?user=` links now land here instead of on People.
