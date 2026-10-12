### Fixed
- **Two lessons taught in one message now become two memory proposals.** The
  signal pass could write both lessons into one memory signal, so the
  improvement agent proposed the merged statement and attached the other
  lesson's signal to it as a duplicate. Each signal-pass call is now given the
  subjects of the conversation's other lessons and states only its own.
