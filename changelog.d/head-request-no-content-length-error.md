### Fixed
- A `HEAD` request no longer makes the server log `RuntimeError: Response content shorter than Content-Length`. The middleware that answers `HEAD` from the `GET` handler left the request marked as `GET` while the response was written, so uvicorn expected a body it never received. The embedded engine's `HEAD` probe of the LLM egress endpoint hit this on every turn.
