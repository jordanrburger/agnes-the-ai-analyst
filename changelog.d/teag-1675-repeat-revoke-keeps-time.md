### Fixed
- **Revoking a token that is already revoked no longer changes when it was revoked.** A repeated
  `DELETE /auth/tokens/{token_id}` or `DELETE /auth/admin/tokens/{token_id}` (and so a repeated
  `agnes auth token revoke`) still answers 204, but the token keeps its first revocation time and
  no second `token.revoke` or `token.admin_revoke` entry is written to the audit log.
