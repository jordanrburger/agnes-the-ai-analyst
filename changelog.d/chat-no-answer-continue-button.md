### Changed
- **A turn stopped because nobody answered a question now offers a Continue
  button instead of telling you to type the word.** The web transcript's stop
  notice carries the control that resumes the turn, and drops the "type
  continue" instruction beside it; Slack, Telegram and any older client keep
  the typed instruction, which is still their only way back. The error frame
  carries a new `resumable` flag — the runner's claim that the stop actually
  landed — so the button is never offered for the variant where the turn may
  still be running. See [`docs/cloud-chat.md`](docs/cloud-chat.md) → *Silence
  is not a dismissal*.
