### Changed
- **People without a profile photo can show their initials on a soft colour
  of their own**, the same colour on every page, instead of a generated cartoon
  face, behind the `person_initials_avatars` switch (off by default). A sign-in
  photo or Gravatar still shows when there is one. Used on artifact cards,
  chat, sharing, admin People, Access and Adoption, my activity, Library, the
  rail account menu and API tokens.
- **Artifact cards no longer load a live preview by default.** The
  `artifact_static_previews` switch is now on by default, so a card shows its
  cover or the page sheet and requests nothing per card; an admin can turn it
  off for live previews.

### Fixed
- **Artifact cards on `/artifacts` without a cover now draw a page sheet** with
  the title and summary (or text lines, or a page sketch for an HTML page)
  instead of a gradient placeholder, an author cover fills the card instead of
  sitting between bands, and the grey strip with an external-link icon under
  every cover is gone. Where live card previews are on, a document renders at
  a readable width on the sheet and every preview follows the Agnes theme
  instead of the computer's. `GET /api/artifacts` rows carry `head_source_type`.
