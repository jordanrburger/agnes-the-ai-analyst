### Changed
- **A chat opened with "Discuss in Agnes" now shows which artifact it is
  about.** A "Discussing: <title> (vN)" line with a link back to the artifact
  sits above the conversation, and comes back when the conversation is
  reopened. The composer is pre-filled with "Summarise this artifact and its
  key numbers." but nothing is sent until you press send.
  `POST /api/chat/sessions` and each row of `GET /api/chat/sessions` carry a
  new nullable `subject` field (`{kind, title, version, url}`), which is
  resolved for the caller under the same access rule as the conversation
  itself.

### Fixed
- **Chat profiles now reach the agent on the `kai-agent` chat provider.**
  This covers Discuss in Agnes, the agent builder, the data-package builder
  and the Studio authors. That provider reads the agent's instructions from
  its workspace package, which never included the session's profile, so
  these conversations ran as a plain chat. A Discuss in Agnes session there
  answered "there's no artifact attached to this conversation". Both chat
  providers now resolve the profile the same way. The profile's instructions
  and its one skill replace the default agent's persona, as they already did
  on the other providers.
- **"Discuss in Agnes" is offered only to readers who can start a chat.**
  Chat must be on for the instance and the reader must hold the `chat` grant.
  Before, readers without chat access saw the item and landed on a no-access
  page.
- **Expired artifact quota counters are now deleted.** They were kept
  forever. The daily artifacts GC (`artifacts-reserved-expire`) now deletes
  hourly counters older than 48 hours and daily counters older than 3 days,
  and never touches a live quota window.
- **The artifact-publisher live-data skill's API example works when
  copied.** The reader host adds its live-data helper after the document's
  own HTML, so the old example called `Agnes` before it existed. The example
  now starts on `DOMContentLoaded` (or the `agnes:data` event). The plugin
  version is now 1.2.1, so installed copies pick up the fix.
