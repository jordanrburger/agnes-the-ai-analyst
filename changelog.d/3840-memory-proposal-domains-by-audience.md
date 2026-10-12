### Fixed
- **A memory proposal names the domain whose readers need the knowledge, not
  every domain its subject touches.** The improvement agent now sees who each
  memory domain is shared with and which teams the lesson's author belongs to,
  and it chooses domains by who should receive the item: usually one, the
  domain shared with everyone or the author's team's domain. Domains no group is
  shared with are no longer offered, since an item there reaches no one. Extra
  domains used to widen delivery and curation, and they kept proposals from
  auto-applying under `approval_policy: auto`, which needs exactly one domain.
  An improvement-agent profile still holding the previous built-in policy,
  unedited, moves to the new one at startup.
