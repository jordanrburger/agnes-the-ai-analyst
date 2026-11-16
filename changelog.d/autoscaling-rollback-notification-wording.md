### Fixed
- **The autoscaling notification tells admins when a resize was put back.**
  When the agent resized an app and then returned it to its old size because it
  did not start or did not answer, the notification said it "would scale up".
  It now says the app was scaled and put back, or that the resize could not be
  done.
