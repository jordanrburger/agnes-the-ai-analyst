### Changed
- **Pausing admin mode now reaches every read path through one decision.** With the
  `admin_pause_covers_reads` switch on (`features.admin_pause_covers_reads`, off by default), an
  admin whose admin mode is paused also sees only the tables their groups reach (the catalog,
  `agnes query` and `GET /api/me/effective-access` show the stack-resolved list instead of every
  table), finds only the marketplace plugins granted to them in knowledge search, holds decision
  rights only through their groups, and counts as an owner-or-admin on collections only as their
  groups allow; memory delivery honours the pause as before. Every read path asks the same
  `admin_reach` decision (`app/auth/elevation.py`), and a guard keeps new code from asking
  `is_user_admin` directly. Admin pages, curation and resuming admin mode are unchanged, and
  commands signed in with a token stay admins. See [`RBAC.md`](docs/RBAC.md#admin-elevation-consent-gate).
