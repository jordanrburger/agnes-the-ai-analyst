### Added
- **A Store entity's owner (or admin) can now change its access tier after
  creation, not just at upload.** `PUT /api/store/entities/{id}` accepts
  `access` (`private` / `everyone`) — `agnes store update --access`, the
  MCP `store_update` tool's `access` param, and a "make private" control on
  the Library's Sharing badge for an already-public skill/agent/plugin.
  Going private is a plain, review-free visibility flip; going public
  re-enters the same guardrail/LLM review pipeline a fresh
  `access=everyone` upload does and lands on `pending`, never straight to
  `approved`.
