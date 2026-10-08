### Fixed
- **Agents no longer tell users their file is "in the Files panel".** The default
  agent prompt and the initial workspace `CLAUDE.md` now say that a deliverable
  written directly in `outputs/` is handed over, that helper and build scripts
  belong in `/tmp`, and that a `.docx` or `.xlsx` gets the same render-and-look
  check as a deck.
- **Helper scripts no longer come back as file chips after a reload,** and a chat
  shared with a co-driver no longer shows them chips whose download is refused.
- **The agent API artifact download no longer fails for file names with accents or
  non-Latin characters** (`GET /api/v1/sessions/{id}/artifacts/{artifact_id}`).
- **The Files panel no longer lists the data-overview files** (`semantic/`) the
  chat adds to the sandbox, so they cannot bury or inflate the count of the
  user's own files.
- **A first message that is only an attachment no longer gets the internal
  attachment instruction as its title.**
- **A crafted `.docx` or `.pptx` that expands to a huge amount of XML is refused**
  before text extraction (64 MiB of markup, 20 000 parts) instead of exhausting
  memory and tying up the shared extraction workers.
- **A large document that cannot be read** (no text layer, password-protected,
  damaged, too slow) is now reported to the assistant with that reason, and a
  second large document in one message is announced as arriving later instead of
  disappearing without a word.
- **A shared agent called under its owner's slug gets a hint** to use the slug that
  `agent_list` returns, instead of a bare `agent_not_found`.
- **The broad-share confirmation for a linked data app no longer recommends
  switching to viewer identity,** which a linked app cannot do.
- **A confirmed broad data-app share is audited only once the share actually
  writes,** not before — a `set_shares` failure, or an `everyone` share with
  no carrier group to hold it, used to leave a `data_app.broad_share_confirmed`
  row for a share that never took effect.
- **A large document's sidecar now says when its end is missing even when the
  turn has room to spare.** The extraction cap could silently cut the cached
  text below what the remaining budget would have allowed, answering with an
  unflagged, incomplete document.

### Changed
- **Confirming a broad data-app share is recorded in the audit log** as
  `data_app.broad_share_confirmed`, with the declared packages, the packages that
  carry access policies and the groups. The unattended-deploy risk record carries
  the policy packages too.
- **The access-policy wording in the data-app confirmation says "row filters or
  column masks"** and the MCP tool descriptions mention `rls_package_ids`.
