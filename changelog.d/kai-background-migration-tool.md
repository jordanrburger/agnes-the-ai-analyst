### Internal
- **Operators can move every recent Kai conversation to native chat with one
  supported tool.** `scripts/ops/native_runtime/kai_background_migration.py`
  exports stopped Kai sandboxes from a local Kai sandbox gateway, plans and
  records the accepted empty workspaces, and runs the background import newest
  first with parallel workers.
