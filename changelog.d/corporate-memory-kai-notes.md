### Added
- Corporate memory reads the notes a Keboola Kai admin approved as a source of proposals for review. They are read-only, through the connection's Keboola Metastore, during the semantic-sources sweep; a note deleted or edited in Kai withdraws the evidence for its old text and proposes retiring the knowledge, or an `update` back to the revision the remaining evidence supports, only when nothing else supports the current one. Nothing is retired automatically. See `docs/corporate-memory-v2.md`.
- `corporate_memory_v2.trust_upstream_approval`, the `memory_trust_upstream_approval` switch (off by default, editable in `/admin/server-config`): a note a Keboola Kai project already approved is applied without a person when its proposal is a verified create or update with no directive findings, exactly one domain, no conflicts and an organization-wide audience. Memory checks are not built yet, so the setting applies nothing for now.

### Changed
- A proposal made from a Keboola Kai note takes the memory domain tagged to its connection instead of the model's pick; a connection with no tagged domain leaves the proposal for a reviewer.
