### Changed
- **Agents building hosted data apps now check first whether the sandbox can
  actually build the app** (npm registry reachable, matching CPU
  architecture) before editing its code, and no longer silently hand-patch a
  prebuilt `dist/` bundle when it can't — nor push an unbuilt source change
  to the draft's branch, since any push auto-reloads the running draft and a
  source-only push would redeploy it against a stale `dist/`. Instead they
  show the human the change and the reason inline in chat and tell them to
  pull the draft fresh, reapply it, rebuild, and push source plus rebuilt
  `dist/` together — no separate applicable patch, since a base recorded
  from this sandbox can go stale under a concurrent Code-tab save. See the
  `agnes-data-apps-extras` skill, §2b.
