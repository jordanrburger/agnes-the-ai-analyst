### Added
- **"Incorporate into a new version" on an artifact's open comments.** On
  `/artifacts/{id}`, an Editor who can start a chat sees the button on every
  open comment of an artifact that still takes versions (not final, not
  trashed). It opens the "Discuss in Agnes" conversation about that artifact
  in the same tab with a pre-filled, never sent, request to fold exactly that
  comment into a new version and mark it addressed there; the agent's version
  submit and status change still go through the usual approval cards. The
  link carries only the comment id — the chat page fetches the comment as the
  signed-in user and builds the sentence from a fixed template that names the
  comment by id only (its title is shown to the reader beside the "Discussing"
  line, never inside the request), so neither a crafted link nor a commenter
  can plant text; a comment the user cannot read leaves the ordinary starter
  question in place, and a request that arrives after the person has switched
  conversations is dropped. (#2983)
