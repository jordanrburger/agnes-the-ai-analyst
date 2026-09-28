### Added
- **Attach an artifact to the conversation you are in.** The chat composer's
  "+" menu gains *Artifact — attach a document you can read*: a searchable
  picker over the artifacts you can read (the same list as `/artifacts`)
  whose search box also takes a pasted artifact link. A pick is staged as a
  chip above the composer (up to five per message) and goes with your next
  message on any web chat — plain, "Discuss in Agnes" or the companion — as
  a server-composed note that names each artifact by identifier and head
  version and tells the agent to read it with `artifact_read` /
  `artifact_query` (or `agnes artifact read <id> --version N` on the docker
  runtime), the titles fenced as untrusted author content. Every reference
  is resolved as you under the "Discuss in Agnes" rule; a link you cannot
  read refuses the message and puts it back in the composer, naming nothing.
  The transcript shows such a message as chips plus your question, and the
  conversation's title comes from the question. Audit action
  `chat.artifact_attached` (ids and a count only). See `docs/artifacts.md` →
  *Attaching an artifact to the conversation you are in*.
