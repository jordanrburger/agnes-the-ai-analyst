### Added
- **Sessions received over telemetry can be downloaded from the Activity
  center, behind the `telemetry_session_download` switch (off by default).** A
  Claude Code or Codex session sent with `agnes telemetry enable` has no
  uploaded file, so its row showed no Download link. With the switch on in
  `/admin/server-config`, the link appears and saves the session as JSONL,
  rebuilt from what the server stored. Only the person who owns the session can
  download it there.

### Fixed
- **A tab opened before view-as started or ended says so.** The view-as ticket
  applies to the whole browser, so a tab loaded earlier kept showing one
  account while its requests already ran as another, and a Download there
  failed with nothing on screen. When you come back to such a tab, a bar at the
  top now names the account you are acting as and offers Reload.
- **A failed session download in the Activity center says why.** Instead of a
  silent failed download, the Sessions view explains that you are acting as a
  different account, that the session is gone, or that your sign-in expired.
