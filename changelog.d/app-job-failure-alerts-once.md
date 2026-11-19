### Fixed

- **A failed App job run notifies admins once, when it ends.** An older
  failure that was not announced when its run ended (for example a run an
  instance workflow started) is no longer announced days later because another
  job of the same app ran, the app was bound to a service account, or the job
  came back to the jobs file. If the notification cannot be sent when the run
  ends, or reaches only some admins, the check that runs every minute sends it
  within the hour to each admin it missed; each admin and the alert webhook
  still get it once.
