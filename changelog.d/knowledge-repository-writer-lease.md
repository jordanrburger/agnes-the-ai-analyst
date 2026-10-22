### Added
- **Personal Knowledge Repositories have a writer lease, so a laptop and a run
  in Agnes never write the same repository at once.** Behind the existing
  `knowledge_repository` switch (Postgres only). A person, or their Scout, takes
  the lease with `agnes knowledge-repo lease acquire` (or
  `POST /api/me/knowledge-repository/lease`, or the `knowledge_repository_lease`
  MCP tool), renews it, and gives it back. Anyone else asking gets
  `409 repository_lease_held` with the holder and its expiry. A lease lasts
  `knowledge_repository.lease_ttl_minutes` (default 20); after that another
  place may take it over. The first lease on a repository turns enforcement on
  for good. From then on, a push must carry the current lease in the
  `X-Agnes-Lease-Token` and `X-Agnes-Lease-Generation` headers. Without it, the
  push is refused with `repository_lease_not_held`; with an old or expired
  lease, it is refused with `repository_lease_lost`. A repository that never had
  a lease keeps accepting lease-free pushes, so an older Scout keeps syncing. A
  stuck lease is freed by its owner with
  `agnes knowledge-repo lease release --force`, which fences the old holder.
  Admins cannot free or take a person's lease. See the "Your Personal Knowledge
  Repository" page.
