### Fixed
- **A conversation could disappear from your chat history for good, and two
  chats open at once was the way to trigger it.** Reported from a live
  instance: a chat vanished from the rail with no way back, while its
  transcript was still accumulating in Analyst sessions. Two independent
  causes, both of them a sweep that treats "empty right now" as "nobody wants
  this". **(1)** Every `POST /api/chat/sessions` soft-archives the caller's
  other empty web sessions — the garbage collection that stops "+ New chat"
  clicked ten times leaving ten `Untitled chat` rows. It excluded only the row
  it had just created, so a session held open in ANOTHER browser tab and not
  yet typed into was archived out from under it; the tab then filled that
  session with real turns, and since nothing un-archives a row, the
  conversation grew where its owner could never see it again. The sweep now
  spares every session somebody is holding — this process's live registry plus
  the ones another gateway's `chat:{id}` routing lease claims, the same two
  terms the concurrency cap counts, so "is anyone using this?" cannot drift
  into two answers — and still collects the empties of tabs that are gone.
  **(2)** The browser archives the conversation it is leaving when that
  conversation has no turns, which is how a live slot gets released for the
  next "+ New chat" instead of 429-ing on your own abandoned sessions. But its
  test was `!_sessionHasTurns`, and a history request that FAILED (offline, a
  500, an open superseded by a faster one) leaves exactly the same absence of
  turns as an empty conversation — so switching agent or starting a new chat
  after a failed load archived a real one. Archiving now requires proof:
  a successful history fetch that came back with zero messages, cleared on
  every open so a stale verdict cannot authorize archiving the next
  conversation. A slot we fail to release costs one refused "+ New chat" until
  it goes idle; a conversation archived by mistake costs the conversation.
  On top of both, a user message arriving for an archived session now
  un-archives it and says so in the log — the race is decided against a
  message that is already on its way, so the one surface that can prove the
  sweep was wrong repairs it. A conversation stranded before this ships is
  recoverable at `/chats` → **Archived** → **Restore**.

### Added
- **The per-user chat concurrency cap is editable in the admin UI**, in
  `/admin/server-config` → Chat access (`chat.concurrency_per_user`, default 3
  — how many conversations one person may have live at once). It used to be
  reachable only by hand-editing `instance.yaml` on the data disk, which is a
  poor answer to "somebody is being refused a chat right now". It is also the
  one chat limit that applies without a restart: every process resolves it per
  new conversation from the merged config, so a save reaches a gateway nobody
  bounced — restarting the app to raise a limit would kill every conversation
  already running, which is the opposite of what the operator is trying to do.
  A value below 1 is refused by the panel and ignored by the runtime (turning
  chat off is `chat.enabled: false`), and the panel renders the cap actually in
  force rather than the built-in default, so a routine chat-section save can no
  longer silently lower a cap set outside the overlay. Reaching the cap still
  refuses only the NEXT new conversation (`429 concurrency_cap`) and never cuts
  a running one short; on the docker provider the host-wide
  `chat.docker_max_total_sandboxes` ceiling applies on top. See
  `docs/cloud-chat.md` → *Cost & limits*.

### Internal
- A cap of `0` already stored in an instance's overlay no longer survives as
  the fallback: that instance booted a `ChatConfig` carrying the zero, so the
  resolver rejected the merged value and then returned the same zero — refusing
  every conversation while logging that it had ignored it. A cap below 1 is now
  in force from no source at all.
- Four more follow-ups from Devin Review on this PR, all in the same fix. **A turn
  this tab did not start now clears its emptiness verdict** — in a co-drive
  session the peer's first message begins a shared turn, and while the verdict
  stood this tab's next "+ New chat" archived and killed a conversation
  somebody else was mid-way through. **The forwarded/role-split delivery path
  restores unconditionally** rather than keying on the session row it read
  before the limit checks, the claim and the append: the sweep can archive the
  row anywhere in that window, and the stale `archived=False` recreated the
  defect on exactly that path. **The sweep now fails CLOSED when it cannot see
  what is live on other gateways** — the cap fails open there, because refusing
  a conversation over a coordination outage is worse, but an incomplete answer
  fed to a sweep is a list of rows to archive. And `chat.concurrency_per_user`
  refuses a boolean (`int(True)` is 1, a cap that refuses everyone a second
  conversation) to match the admin panel's contract, while still reading a
  hand-written `"6"` as six.

- `scripts/dev/chat_history_e2e_check.py` — the manual end-to-end check for the
  defect above: two Chromium tabs against a real server (kai-agent provider
  against the stub engine), so the create/live-session race travels the whole
  path the in-process tests cannot see. Its five behavioural checks fail on the
  commit before this one and pass on it; the docstring says how to run both
  sides, since a scenario that passes on both proves nothing.
