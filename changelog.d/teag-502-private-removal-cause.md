### Fixed
- **`agnes update` names each private session it could not remove from the server, and why.** The
  `private-removal` row lists the session ids with the cause (an HTTP status, a failed request, or a
  server that cannot remove an uploaded copy yet) and counts each session once instead of once per failed call. A
  request that timed out is reported as not confirmed, since the server may have finished it, and is
  checked again on the next update. When another `agnes push` holds the workspace, the row says it was
  skipped instead of disappearing. `agnes mark-private` and `agnes push` tell a timeout apart from a
  refusal the same way.
