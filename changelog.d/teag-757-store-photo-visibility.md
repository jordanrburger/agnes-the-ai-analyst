### Fixed
- **A store item's cover photo is served only to people who can see the
  item.** `GET /api/store/entities/{id}/photo` answered another user's
  private item with its image while every other store route answered 404;
  it now answers `404 photo_not_found` for an item the caller cannot see,
  the same as for an id that does not exist. The photo is cached `private`
  instead of `public`.
