### Fixed
- **`agnes self-upgrade` and the session-start update work again for a uv tool install in any tool
  folder.** An install that uv placed outside the folder `uv tool dir` prints, or one whose `uv` was
  not on PATH, was upgraded with pip, which a uv tool install does not have, and failed with
  `No module named pip` on every new build. The CLI now recognises a uv tool install by the
  `uv-receipt.toml` uv writes into it and reinstalls that same install, finding `uv` on PATH or in
  the folder Agnes keeps it in on Windows. When the installer the CLI needs is missing (no `uv` for a
  uv tool install, no pip in any other environment) nothing is installed and `agnes update` says
  why and how to recover.
