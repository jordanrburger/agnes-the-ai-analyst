### Added
- `GET /api/v1/wallet/finance/mandates/{mandate_id}` answers one Spending Mandate for Agent Wallet managers and Finance Readers: its Funding User and agent by name, usage in its enforcement window (this UTC month or lifetime, with bounds), the limits that bind it, its lifecycle and who revoked it, when and why. An unknown mandate answers `404 mandate_not_found`.
