### Removed
- **The `Engagement-Scoped` memory domain is no longer created on every
  instance, and session analysis no longer labels a lesson `engagement`.** The
  domain was a consulting-firm concept in the core feature; an engagement is a
  group plus a domain like any other team. On upgrade, an instance's
  `Engagement-Scoped` domain is deleted only when it is still exactly as seeded
  and nothing uses it (no item, revision, proposal, grant or source tag), as
  a soft delete an admin can undo like any deleted domain
  (`POST /api/admin/memory-domains/{id}/restore`). One
  that is in use stays, as an ordinary domain an admin can rename or delete. A
  lesson about one client or project is now labelled `team`; lessons already
  labelled `engagement` keep working and are treated the same way.
