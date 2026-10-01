### Changed
- **Ask Agnes and Discuss in Agnes open one conversation in the chat.**
  **Ask Agnes** on an artifact (the reader menu, the detail page's Ask
  button) now opens the full chat with the document docked beside the
  conversation, and continues your latest conversation about that artifact
  or starts one. **Discuss in Agnes**, and **Incorporate into a new version**
  on a comment, land in the same conversation whenever Ask Agnes is turned on
  for the artifact; where it is not, they open a regular chat about the
  artifact as before. Every write in that conversation asks for approval, it
  closes when the artifact's chat is turned off or its pinned agent changes,
  and a new **New conversation** button beside the "Discussing" line starts
  over about the same artifact. `/artifacts/<ref>/ask` redirects to
  `/chat?artifact=<ref>&ask=1` (carrying `&v=N`), or shows a short refusal
  when Ask Agnes is not available; a plain `/chat?artifact=<ref>` link is
  upgraded the same way when the artifact is askable on the Postgres
  app-state backend.
- **The separate Ask Agnes companion page is retired.** `POST
  /api/chat/sessions` with `profile: "artifact-companion"` answers
  `410 profile_retired`. Companion conversations started earlier are now
  listed in the chat history and keep working under their own rules;
  `POST /api/chat/sessions/{id}/open-in-full-chat` stays for them.
