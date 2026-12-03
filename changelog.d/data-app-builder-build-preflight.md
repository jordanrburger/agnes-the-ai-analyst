### Changed
- **Agents building hosted data apps now check first whether the sandbox can
  actually build the app** (npm registry reachable, matching CPU
  architecture) before editing its code, and no longer silently hand-patch a
  prebuilt `dist/` bundle when it can't — they commit the source change, tell
  the user a real `npm run build` is still needed, and record the gap on the
  draft and the app's `CLAUDE.md` instead. See the `agnes-data-apps-extras`
  skill, §2b.
