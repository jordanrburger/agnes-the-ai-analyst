### Changed
- **Revoking a spending budget, removing a table from a data package and
  deleting a data app's file now ask first.** The dialog names what is removed
  and what is lost. A new UX principle, `destructive-confirms`, makes every
  irreversible action ask through `ConfirmAction` (or offer Undo when it can be
  taken back), and a guard keeps new delete buttons from skipping it.
