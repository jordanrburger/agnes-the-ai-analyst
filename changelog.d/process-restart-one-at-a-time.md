### Fixed

- Restarting the API, gateway or worker from **Restart processes** now restarts their processes one at a time, each waiting until the previous one is ready again (or at most five minutes), instead of stopping every replica at once and briefly refusing all requests.
