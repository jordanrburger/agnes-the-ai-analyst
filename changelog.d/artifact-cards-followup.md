### Fixed
- **Long lists with people avatars no longer re-read the page setup for every
  avatar.** `PersonAvatar` reads the `person_initials_avatars` switch once per
  page. With live card previews on, the theme pin also covers stylesheets added
  in one batch, `@import`ed sheets and rules inserted from script, and the
  `artifact_static_previews` description names the page sheet and says it is on
  by default since 2026-11-11.
