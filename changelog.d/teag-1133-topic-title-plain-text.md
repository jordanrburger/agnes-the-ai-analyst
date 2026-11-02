### Fixed
- **Agent topic titles are plain text.** Opening or renaming a topic with an agent, on the web, with
  `agnes chat topic new|rename` or through the API, now refuses line breaks, control characters and
  invisible formatting characters such as right-to-left overrides and zero-width spaces (`422`), the
  same rule conversation titles and agent names follow. A topic an agent opens with
  `post_to_conversation` has such characters removed from its title. Titles stored earlier are kept.
