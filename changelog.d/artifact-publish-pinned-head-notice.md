### Fixed
- **Publishing to an artifact with a pinned current version now says readers still see the pinned version.**
  `agnes artifact update` and `agnes artifact page update` print the version readers see and the
  command that shows the new one; the publish API and the `artifact_update` and
  `artifact_page_publish` tools return `head_version` and `head_pinned`.
