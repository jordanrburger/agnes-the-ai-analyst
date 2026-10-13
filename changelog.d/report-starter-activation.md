### Fixed
- A report opened while its per-reader data was still waiting for the version's security check stayed empty until the page was reloaded; it now loads its numbers as soon as the check passes.
- Shared-data artifacts queue their first run when queries and settings become valid, instead of waiting for someone to press Refresh.

### Changed
- New reports and the publishing guidance recommend per-reader data by default, and shared data only with an explicitly chosen service account that covers the audience.
