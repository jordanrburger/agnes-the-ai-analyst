### Changed
- **An artifact's owner can now remove any group from its sharing.** A group
  an Admin or a previous owner added — one the owner is not a member of — used
  to be locked on the artifact's page; its row now has a working Remove, and
  `PUT /api/sharing/artifact/{id}` takes `remove_group_ids` to drop it on both
  grant layers (`agnes artifact share --remove`, MCP `artifact_unshare`).
  Taking access away is never refused, also not by the live-data audience
  rule. Adding a group, or raising a foreign group's role, stays limited to
  the groups the caller may share into.
- **"Not covered by the live-data account" refusals now say who and what to
  do.** A `409 audience_exceeded` from sharing, the link setting, the data
  settings or an ownership transfer names the groups (and, to the owner or an
  Admin, the people) the service account does not cover, and its hint lists
  the ways out: remove those grants, ask an admin to widen the account's
  artifact audience, or switch live data to per-reader mode. Narrowing the
  link while existing sharing is uncovered stays refused, now with that
  explanation shown on the artifact's page instead of a generic error.
- **A trashed artifact is visible only to its owner and Admins.** Everyone
  else — Editors included — gets 404 from every artifact endpoint and no
  longer sees it in lists or among their watches; only the owner or an Admin
  can restore it.
- **Artifacts can no longer be granted through the generic admin grant
  API.** `POST /api/admin/grants` / `agnes admin grant create` with
  `resource_type=artifact` answers `422 use_artifact_sharing` pointing to
  `PUT /api/sharing/artifact/{id}` / `agnes artifact share`, and the access
  page no longer offers artifacts. Existing grant rows keep working.

### Fixed
- **A group holding only a Commenter or Editor role, with no plain read
  grant, now shows up on the artifact's page.** Such a group had no row in
  the sharing table's read-grant list, so its Remove button never rendered
  and the owner had no way to take the role back from the page.
- **Sharing a trashed artifact is refused.** `PUT /api/sharing/artifact/{id}`
  used to accept new or changed grants on a trashed artifact, which then took
  effect only once it was restored — a change that appeared to do nothing at
  the time. It now answers `409 artifact_trashed`; restore the artifact
  first.
- **Giving "everyone" a Commenter or Editor role on an artifact is now a clear
  refusal instead of a server error.** `everyone` is a sharing scope, not a
  group, so it can only be a Reader; `PUT /api/sharing/artifact/{id}` with
  `levels: {"everyone": "commenter"}` (or `editor`) answers
  `422 invalid_level` and writes nothing.
- **Adding a group to a live-data artifact now checks every group it stays
  shared with.** A group an Admin shared (or a previous owner's) that the
  owner cannot share into is kept by the save, but it was left out of the
  service account's audience check, so an owner could add a group to an
  artifact whose existing sharing the account no longer covered. Such a save
  is now refused with `409 audience_exceeded`, as documented; removing groups
  or people is still never refused.
- **A former owner or Editor can no longer change who an artifact reaches in
  the moment after losing access.** Changing an artifact's visibility, its
  instance-wide audience or its live-data settings checked the caller's role
  when the request arrived and not again once it had waited its turn behind
  a concurrent ownership transfer or sharing change. A request that was
  already in flight when an admin transferred the artifact, or when the
  owner removed someone's Editor role, could still commit. These writes now
  re-check the caller's role against the artifact as it is at the moment of
  the write, as sharing already did; the late request is refused. Admins are
  unaffected.
- **A levels-only sharing update no longer drops a foreign group's read
  access.** `PUT /api/sharing/artifact/{id}` with `levels` but no
  `group_ids` used to rebuild the read-grant set from only the groups the
  caller may share into, so naming a foreign group (an Admin's or a
  previous owner's share) just to lower its role also removed its plain
  read grant. Only `remove_group_ids` takes a foreign group's read access
  away now; an untouched or re-leveled foreign group keeps reading.
- **Removing a foreign group from the artifact's page no longer silently
  no-ops while the group picker is still loading.** The owner's Remove
  button used to learn a row was foreign only once the async
  `/api/sharing/groups` fetch resolved; a click before that (or after the
  fetch failed) queued nothing for `remove_group_ids`. The page now renders
  `data-foreign` on the row itself, so Remove always knows.

### Internal
- A model-based test of artifact access control
  (`tests/db_pg/test_artifacts_access_model.py`): a reference model of the
  documented sharing, ownership, trash and live-data audience rules runs side
  by side with the real API over seeded random walks, compares every
  person's effective level, list membership and reader-host level after each
  step, and shrinks a divergence to a minimal sequence of operations.
- A TLA+ model of artifact sharing concurrency
  (`formal/artifact_sharing/`): the sharing PUT (two owners and an admin), the
  admin ownership transfer, the reach-changing settings writes, a reader's
  data token, the post-commit grant notification and an admin narrowing a
  backing account's audience, checked for unauthorised writes, token
  freshness, the live-data audience rule and lost updates, with dedicated
  configs pinning the pre-fix re-authorisation bug and the accepted
  concurrency limits; the generic-admin-grant config now checks clean, and
  an owner's removal of a group outside their own is checked never to be
  refused.
