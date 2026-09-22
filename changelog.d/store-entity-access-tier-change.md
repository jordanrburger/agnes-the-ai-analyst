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
- **`access` can no longer be combined with any other mutable field
  (`file`/`--zip`, `name`, `description`, `category`, `video_url`, `photo`,
  `title`, `tagline`) in the same request** (400
  `access_change_must_be_standalone`, widened from the original
  `file`-only `access_and_file_not_combinable` restriction) — the
  access-transition review inspects the on-disk bundle, but a request's
  other fields are not written into that bundle until later in the same
  update, so combining them let review run against proposed content it
  never actually saw (or a stale value it saw instead of the new one).
  Change access on its own, then edit metadata as a separate call.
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
