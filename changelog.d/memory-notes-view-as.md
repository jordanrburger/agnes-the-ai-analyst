### Fixed
- **An admin viewing as someone no longer sees that person's Memory Notes.**
  Viewing as a person swapped in their identity, so three reads returned the
  person's private notes to the admin:
  - `GET /api/me/memory/notes`;
  - the person's notebook on `GET /api/v1/agents/{agent_id}/memories`, which
    `/settings/memory` reads;
  - the "Remembered" notes above the chat composer.

  Now `/api/me/memory/notes` answers `403 view_as_not_allowed`, the default
  agent's notebook answers `404`, and the chat page shows no notes. A named
  agent's notebook shows only the notes its owner shared with every caller,
  which admins see anyway.
