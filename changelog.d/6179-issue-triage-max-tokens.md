### Fixed
- **Issue triage no longer fails on a call that needs more than 300 output tokens.** A triage call that
  reached its 300-token limit before finishing its answer failed and sent the report to the default
  responder. The limit is now 1,024 tokens; a call that still reaches it fails the triage as before, and
  the stored reason stays capped at 300 characters (#6179).
