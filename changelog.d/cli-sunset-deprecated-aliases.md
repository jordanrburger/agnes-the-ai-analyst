### Removed
- **BREAKING** The deprecated CLI aliases that were kept for one release are
  gone. Each one was a hidden (or "deprecated alias of …") spelling that kept
  an old script working after a rename; an old spelling now fails with `No such
  command`. Use the current one:
  - `agnes connectors …` / `agnes connector …` → `agnes tools …`
  - `agnes admin usage …` → `agnes admin telemetry …`
  - `agnes stack artefacts …` → `agnes stack collections …`
  - `agnes admin semantic-model <cmd>` → `agnes admin semantic <cmd>`, except
    `export` and `validate`, which are `agnes semantic-model export|validate`
  - `agnes admin semantic-source …` → `agnes admin semantic source …`
  - `agnes admin semantic-layer coverage` → `agnes admin semantic keboola-import`
  - `agnes semantic-model health|mute|mutes|unmute|coverage …` →
    `agnes admin semantic <same>`
  - `agnes semantic-model feedback list|resolve` →
    `agnes admin semantic feedback list|resolve`

  Update any script or runbook that still spells one of these the old way.
  `agnes self-update` is not part of this: it is a permanent synonym of
  `agnes self-upgrade`, never a deprecation.

### Changed
- **The hints and copy that still named an old spelling now name the current
  one.** `agnes onboard` points at `agnes tools show <slug>`, the admin usage
  page and `agnes chat cost --help` point at `agnes admin telemetry …`, and the
  workspace `pre_tool_use` hook no longer lists the removed semantic-layer
  spellings (it keeps prompting for every current one).
