### Fixed

- **A chat agent can open an artifact from its link again.** Passing a reader
  link to an `agnes artifact` command in the chat sandbox was refused as an
  outbound connection to an unknown host, and the agent then told the user it
  could not open the document. The link is now treated as the artifact's name,
  as the command uses it. The collaboration skill reads a shared artifact
  through the artifact tools and the CLI instead of downloading its Markdown
  export, and says how much of a long document it read. `agnes artifact`
  commands in a chat sandbox also accept a four-word link
  (`https://<agnes>/a/<four-words>`), which they refused as another
  instance's.
