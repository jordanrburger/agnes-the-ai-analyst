### Fixed
- **Signed-out callers no longer learn which features are switched off.** A
  request without credentials to a feature-gated route (SharePoint
  administration, ontology drafts, certified queries and metric approvals,
  company decisions, chat channels, agent profiles and conversations, the
  Home dashboard, the wallet and others) now answers `401` instead of a
  `404`/`409` naming the disabled feature and its setting. The SharePoint
  administration routes and service accounts answer `403` to a signed-in
  non-admin. Behaviour for signed-in callers allowed to use the route is
  unchanged.
