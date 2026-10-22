### Fixed

- An app in the Artifacts list and on its own page offers Open only when the server says the app answers (`reachable`), so a stopped or failed app, or a hosted app on an instance that cannot serve apps, no longer links to a dead page. While an app is deploying, its page checks readiness every few seconds and updates its status the moment the app is up.
