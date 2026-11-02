### Internal
- The migration-renumber workflow refuses a pull request with a symlink that `main` does not have at the same path with
  the same target, and says which on the pull request, because preparing the renumber followed symlinks out of the
  checkout in the job that holds the push token. Its comment and `docs/migrations.md` now say that a person's approval
  carries over a renumber push, while an approval from Devin's verdict comes back once Devin has analysed the new head
  clean.
