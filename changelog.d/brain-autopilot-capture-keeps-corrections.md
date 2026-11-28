### Changed
- **With Brain autopilot on, company memory keeps the corrections and facts people teach
  Agnes.** A correction is no longer lost because the model's quote did not match the
  conversation word for word or because the model returned an empty statement: the quote is
  matched loosely against everything the person said, falls back to the person's own message,
  and an empty statement gets one stricter retry. Off by default (`features.brain_autopilot`).
