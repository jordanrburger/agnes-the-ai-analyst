### Fixed
- **Restoring an artifact from the bin no longer reports success while a
  purge running at the same moment deletes it.** Restore and purge now change
  the artifact under a row lock and re-check its status there, so exactly one
  of them wins: a restore that answers 200 leaves a live draft, the losing
  purge answers 409 `invalid_state`, and of several parallel restores one
  answers 200 and the rest 409.
