### Removed
- **Read aloud for artifacts is removed before release.** Its voice server ran inside the app container and used most
  of the container's CPU, which slowed every page on the instance. The `artifact_read_aloud` switch, its settings, the
  worker job, the voice build in the image and the viewer controls are gone. A future version would run speech
  synthesis outside the app container.
