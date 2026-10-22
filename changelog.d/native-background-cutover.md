### Fixed
- Managed native chat cutovers can explicitly defer old workspace imports until after startup. Restore-verified database backups and a sealed pending inventory remain required; new chats can run while old chats wait for their verified snapshots. The original offline migration gate remains the default.
