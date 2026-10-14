### Added
- **Promote a source gap into Review.** On the `/admin/improvement/source-gaps`
  tab, an admin can promote a source gap found in conversation, from its row
  or its page: into a memory proposal in Review (keeping its evidence and the
  rule it implies, and running its checks), or into a semantic-layer proposal
  at an address when a model covers the dataset. Also
  `POST /api/memory/proposals/{proposal_id}/promotion` and
  `agnes admin memory proposals promote`.
- **A proposal only admins can see is never approved automatically.** A
  promoted source gap and a proposal moved over from the semantic layer now
  always wait for an admin, whatever the instance's approval policy.
