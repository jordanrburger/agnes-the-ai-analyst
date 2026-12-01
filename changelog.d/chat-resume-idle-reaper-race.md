### Fixed
- **Reopening a chat that had been idle no longer fails now and then with "chat sandbox could not start".**
  The idle reaper could pause a sandbox while it was being woken up, so the next write to it was refused.
  The reaper now leaves a session alone while it resumes, and a resume counts as activity.
