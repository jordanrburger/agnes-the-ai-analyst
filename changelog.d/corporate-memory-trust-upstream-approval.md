### Added
- `corporate_memory_v2.trust_upstream_approval` (off by default, editable in `/admin/server-config`): a note a Keboola Kai project already approved is applied without a person when its proposal is a verified create or update that names exactly one domain and conflicts with nothing. Memory checks are not built yet, so the setting applies nothing for now.

### Changed
- A proposal made from a Keboola Kai note takes the memory domain tagged to its connection instead of the model's pick; a connection with no tagged domain leaves the proposal for a reviewer.
