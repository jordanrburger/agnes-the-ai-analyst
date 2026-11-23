### Added
- **The session sensitivity HTTP provider can receive compressed requests.** With `session_analysis.sensitivity.http.gzip: true`, each rating request is gzip-compressed and sent with `Content-Encoding: gzip`, so a long session fits under a provider's request size limit. Off by default; turn it on only when the provider accepts it.
