### Fixed

- Restarting the API, gateway or worker from **Restart processes** now restarts their processes one at a time, each waiting until the previous one serves again, instead of stopping every replica at once and briefly refusing all requests.
