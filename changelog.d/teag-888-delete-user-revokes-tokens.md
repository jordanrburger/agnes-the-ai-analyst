### Fixed
- **Deleting a user now revokes its personal access tokens.** Before, the
  tokens of a deleted user kept no revocation time, so the admin **Tokens**
  page and `GET /auth/admin/tokens` listed them as Active and counted them,
  although they no longer signed anyone in. `DELETE /api/users/{user_id}`
  (also with `hard=true`) and `agnes admin remove-user` now mark every
  unrevoked token of that user revoked in the same step; tokens revoked
  earlier keep their original revocation time. Tokens left behind by
  earlier deletes are not changed.
