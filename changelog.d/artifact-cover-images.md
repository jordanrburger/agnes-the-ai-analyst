### Added
- Artifacts have a cover image. An Editor can upload one (`agnes artifact create --cover FILE`, `agnes artifact cover set|clear`, the `artifact_set_cover` and `artifact_clear_cover` agent tools, or the API); without one, Agnes uses an image found inside the document, else draws a card from the title and summary.
- The public link of an artifact without a password now shows its cover, title and summary when shared on Facebook, LinkedIn, Slack and similar services. Links that need sign-in or a password show no preview.
- The Artifacts library has a tiles view that shows each artifact's cover, and the grid in Artifacts with search and filters shows the cover instead of the live preview when one is set or extracted. `agnes artifact show` and `artifact_get` report the cover source.
