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
- **Selection grounding.** The passage a reader highlights rides with their
  question as `selection` on the `user_msg` frame and is grounded by the
  server, never trusted from the frame: honoured only on an
  `artifact-companion` session (anywhere else the frame is refused with a
  `user_message_nack` naming `selection_unsupported`), re-capped
  (`exact` 1..2000, `prefix`/`suffix` ≤ 64, text only — over the cap is
  refused as `selection_invalid`, never trimmed), and verified against the
  text of the version the conversation is BOUND to, read as the reader,
  with the comment anchor's normalisation made whitespace-insensitive so a
  selection across table cells verifies; a repeated passage is narrowed by
  its context and otherwise reported as occurring N times, and a passage
  not found is kept as "what the reader saw on screen, unverified". The
  persisted question carries one server-rendered block ahead of the text —
  the verdict, then the quote and its context inside the same nonce-fenced
  untrusted envelope `artifact_read` uses — and the audit row
  (`chat.companion_selection`) records the verdict and lengths only. A
  reload of the companion page shows a restored question with its quote
  as the chip it was sent with.
- **Open in full chat.** The companion page's toolbar button copies the
  conversation, whole, into a NEW full-policy `artifact-discuss` session on
  the same artifact (`POST /api/chat/sessions/{id}/open-in-full-chat` —
  owner-only, the companion's binding must still validate, `201 {id, url,
  messages_copied}`) and opens it in the same tab; the companion session
  itself is left as it is. Token counts are not copied, so the copy does
  not count against the new conversation's budget twice.
- **Continue the conversation.** `GET /api/chat/sessions?profile=
  artifact-companion&subject=<ref>` now projects the bound version on a
  companion row (`profile_context: {version}` — nothing else of the
  binding), so a reload of the companion page picks the conversation up
  where it was instead of starting a fresh one.

### Fixed
- **Ask-mode embed codes for public-link readers.** `POST
  /api/artifacts/{ref}/embed-codes` with `purpose: "ask"` now authorises by
  the rule the companion page and the companion binding already use — a
  signed-in reader who reaches a public artifact by its CURRENT share id
  with no grant of their own may mint — so the frame opens for the same
  reader the page admits; by the internal id, or by a rotated link, it is
  the same 404 as before. Plain `embed` codes keep their narrower rule.
