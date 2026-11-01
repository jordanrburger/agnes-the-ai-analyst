### Fixed
- **A triage answer that runs long is now decided instead of failing.** Issue triage allowed the model
  300 output tokens, and an answer cut off there failed the triage and sent the report to the default
  responder. The ceiling is now 1,024 tokens; an answer still cut off fails the triage as before, and the
  stored reason stays capped at 300 characters (#6179).
