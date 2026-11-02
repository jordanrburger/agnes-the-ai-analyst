### Fixed
- A link that selects a design system on the Systems tab of Artifacts now opens
  it selected even when it is older than the 200 newest design systems the tab
  lists; `GET /api/design-systems/{ref}` now also returns the owner, style
  guide link and preview fields the list returns. (TEAG-1138)
