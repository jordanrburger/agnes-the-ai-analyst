### Fixed

- **A chat agent reads an artifact from its four-word link.** Agents opened an
  artifact link in their browser, which is not signed in to Agnes, and told
  the user the artifact was behind a sign-in or not shared with them. They are
  now told to read an artifact link with the artifact tools or
  `agnes artifact read <link>`. `agnes artifact` commands and the artifact
  tools also accept the four words of a link on their own
  (`aloha-good-femur-thing`).
