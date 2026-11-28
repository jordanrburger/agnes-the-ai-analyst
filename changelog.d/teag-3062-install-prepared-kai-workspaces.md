### Added
- **Operators can install every waiting Kai workspace at once.** A chat that
  started on Kai got its prepared workspace back only when someone opened it
  again, so unopened chats kept their snapshots waiting.
  `prepare_chat_runtime.py --background --install-prepared` installs them all
  without starting a sandbox and switches each chat to native chat; add
  `--dry-run` to check the snapshots and see how much disk the restore needs.
  A chat that is open is skipped, and a repeated run continues where the last
  one stopped.
