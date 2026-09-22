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

### Fixed
- **An access-tier change is now atomic with the rest of the same `PUT`
  request** — an invalid `category` (or any other field) in the same
  request no longer leaves the entity's visibility/submission state
  partially changed before the 400 is returned.
- **`access` can no longer be combined with a bundle replacement (`file`
  / `--zip`) in the same request** (400 `access_and_file_not_combinable`)
  — the two are independent review workflows that could otherwise race or
  strand an approved replacement bundle.
- **An access-tier change on an archived entity is refused** (400
  `entity_archived`) instead of silently un-archiving it as a side effect
  of the visibility flip.
- **Privatizing an organization-published entity is refused** (409
  `private_entity_cannot_be_org_published`, same conflict `PUT
  /api/store/entities/{id}/publisher` already uses) instead of leaving a
  hidden-but-organization-published row.
- **The Library's Sharing badge no longer offers "make private" on an
  organization-published item** — that action always fails with 409
  `private_entity_cannot_be_org_published`, so the badge now explains why
  instead of wiring a doomed click.
- **Going private → everyone now re-runs inline guardrail checks against
  the entity's live bundle** before re-entering review, instead of
  assuming an old bundle that passed at upload still passes under
  whatever rules are current — a bundle that no longer clears them is
  rejected the same way a fresh upload would be, with no visibility
  change and no submission created.
- **That private → everyone re-check now runs before any part of the
  request is persisted, and against the request's own proposed
  `description` rather than the entity's stale on-record one.** A
  combined request (`access=everyone` plus a new `description`/`category`/
  etc.) previously could have its metadata written via the update path
  before the access-tier check ran, and the check itself validated the
  OLD description instead of the new one — so a bad new description went
  unchecked while a stale old one could needlessly block. Both are now
  validated up front; a rejected combined request leaves the entity's
  metadata and access tier fully unchanged.
