### Fixed
- **Admins are no longer asked to decide group share requests for an agent or
  agent template that everyone can already use.** When an agent or template
  becomes available to everyone (an approved Everyone request, an Everyone
  grant on `/admin/access`, or a template the store publishes), its waiting
  requests for single groups close on their own as withdrawn with the note
  "Closed automatically: already shared with everyone". They leave the
  `/admin/agents/requests` queue, its count and the admin inbox, and the
  owner's Share dialog stops showing them as waiting, with no "Declined"
  notice. A group asked for on something everyone already has is not queued.
  The admin-queue refresh job closes any that were left waiting before this
  change.
