### Added
- **Artifacts: "Ask Agnes" per artifact.** An Editor turns the companion
  chat on for one artifact and may pin one of their own agents, whose
  instructions the companion adopts (the reader's own access always
  applies), on all four surfaces: the artifact detail page's new *Ask Agnes*
  panel (rendered only while the instance switch `artifacts.chat.enabled` is
  on; the agent picker lists the viewer's own agents plus *None*), `PATCH
  /api/artifacts/{id}` (`chat_enabled`, `chat_agent_id`), MCP
  `artifact_settings` (`chat_enabled`, `chat_agent`) and `agnes artifact
  settings --chat/--no-chat --chat-agent <slug|id|none>`. Every artifact
  response now carries `chat_enabled` and `chat_available` (switch AND
  opt-in); the pin (`chat_agent_id`, `chat_agent_name`) is manager-only.
  Ask-mode embed codes are minted only under the same two gates.
- **Reader menu "Ask Agnes"** and a detail-page **Ask** button, offered under
  the "Discuss in Agnes" guard whenever the artifact's chat is available —
  same tab, linking the companion page `/artifacts/<share id>/ask`
  (`docs/artifacts.md` → *Companion chat ("Ask Agnes")*).
- **The companion page, `/artifacts/<ref>/ask`.** The artifact framed on
  the left (the reader host's ask-mode embed, opened with a one-time code
  the page mints), a companion chat on the `artifact-companion` profile
  docked on the right, stacked on narrow screens. Toolbar: a *Select* mode
  (Off / Text — highlight a passage in the document and it is staged as a
  text-only chip that rides along with the next question; nothing is sent
  until Send), the version chip with *Switch to latest* when an older
  version is open (`?v=N`, a new conversation per version), and the way
  back to the artifact. The page is gated like "Discuss in Agnes" (a
  public link opens by its current share id only; anything unreadable is
  the ordinary 404) and shows a plain refusal — never the chat — when the
  instance switch is off, the artifact has not opted in, or the reader may
  not start a chat. It sends its own Content-Security-Policy
  (`img-src 'self' data:` plus `frame-src <reader host>`), so an assistant
  answer can never load a remote image; the rail avatar shows initials
  there. `BuilderPreview.send(text, extra)` can now carry a `selection`
  on the `user_msg` frame; every existing caller sends the same frame it
  always did.
