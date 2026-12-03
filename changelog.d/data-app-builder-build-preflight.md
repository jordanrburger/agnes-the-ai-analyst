### Changed
- **Agents building hosted data apps now check first whether the sandbox can
  actually build the app** (npm registry reachable, matching CPU
  architecture) before editing its code, and no longer silently hand-patch a
  prebuilt `dist/` bundle when it can't — nor push an unbuilt source change
  to the draft's branch, since any push auto-reloads the running draft and a
  source-only push would redeploy it against a stale `dist/`. Instead they
  hand the human a patch in chat (never in the draft's description, which
  would overwrite any summary already there) and tell them to apply it,
  rebuild, and push source plus rebuilt `dist/` together. See the
  `agnes-data-apps-extras` skill, §2b.
