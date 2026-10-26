### Fixed
- **Revoking a Cowork setup token now also revokes the access token baked into
  the same bundle.** `DELETE /api/user/setup-tokens/{id}` used to delete only
  the setup token, so a leaked bundle ZIP kept working through its pre-baked
  24-hour access token. Bundles generated before this release are not linked;
  revoke their "Agnes Cowork Setup (auto-generated)" token under `/auth/tokens`.
