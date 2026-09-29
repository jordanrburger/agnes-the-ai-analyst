### Fixed
- **Calling a shared agent by the name shown in `agent_list`/`GET /api/v1/agents`
  no longer 404s.** A row the caller does not own now reports the agent's id
  under `slug` instead of the owner's private slug, since `(owner_user_id,
  slug)` is the only unique key on `agents.slug` and the runtime routes
  (`agent_ask` / `POST /api/v1/agents/{slug}/responses`) already resolve a
  non-owner's `slug` argument as an id. Affects the Desktop/MCP and CLI
  callers of a shared agent.
- **The chat sandbox image can now self-check a generated `.docx`/`.xlsx`.**
  `libreoffice-writer` and `libreoffice-calc` join the already-installed
  `libreoffice-impress`, so the same render-and-look self-review loop that
  covers a `.pptx` can also run for a document or spreadsheet. Bumps the
  sandbox image's `agnes.chat-sandbox.contract` label to `7` — rebuild the
  image after upgrading.
