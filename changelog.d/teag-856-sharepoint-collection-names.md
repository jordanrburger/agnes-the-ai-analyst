### Fixed
- **A collection created from a SharePoint source no longer keeps a blank or padded name.** The
  admin routes that create a collection from a typed name (`scopes/bulk`, `collections/consolidate`,
  `split-plan`, `splits`, `splits/merge`) now trim it and refuse one with no visible character
  with 400 `collection_name_empty`, as `POST /api/collections` does. A dry run refuses the same
  name and shows the trimmed one.
