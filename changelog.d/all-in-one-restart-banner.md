### Fixed
- **Server config no longer claims a saved chat/server setting "isn't live
  yet" after the process genuinely restarted.** On a single-process instance
  (the default, and every fleet instance), the pending-restart check only
  trusted an explicit "Restart now" click; an infrastructure-level restart
  (a VM replacement, a container restart) was invisible to it, so the banner
  stayed stuck forever even though the change was already live.
