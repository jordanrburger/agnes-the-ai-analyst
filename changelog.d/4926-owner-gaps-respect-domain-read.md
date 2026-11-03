### Fixed
- **A metric owner no longer sees or decides a fix source gap from a memory domain they cannot read.** A gap whose domains the owner has no read grant on is left out of the metric's waiting list, returns 403 on its detail and cannot be decided; a gap with no domain is unchanged.
- **The admin source-gap alert counts a fix gap again when its metric owner cannot read its domain.** A domain that was deleted no longer counts as readable for the owner.
