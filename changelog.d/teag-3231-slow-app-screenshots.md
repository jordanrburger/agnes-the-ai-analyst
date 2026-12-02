### Fixed
- **App screenshots wait for slow apps to finish loading.** An app that does not set the ready marker
  is now photographed once its requests have finished, up to the screenshot time limit, instead of at
  most 3 seconds after the page loaded, so an app that fetches its data slowly after waking no longer
  gets a card picture of its loading screen. Artifact page pictures are unchanged.
