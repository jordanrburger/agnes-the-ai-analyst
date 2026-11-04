### Added
- **The source card says when a claim extraction pass was skipped because a trial or re-read was in flight**, and how many documents are waiting. The note clears when the next corpus pass starts. `GET …/extraction/status` and the fleet route also carry it as `facts_pass_skipped`.
