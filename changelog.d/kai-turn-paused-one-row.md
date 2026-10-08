### Fixed
- **A chat turn the kai engine paused to prevent runaway spend is now
  recorded as paused, not as a success.** The pause notice used to be saved
  as a second message after the answer had already closed the turn, so the
  agent run and its trace showed success. The turn's lookup also returned
  the notice instead of the answer, and a message queued behind the paused
  turn could take the notice. The answer itself now carries the pause: the
  run fails with `turn_paused`, and the answer is saved once, marked as
  paused, under its own turn. An agent job paused before saying anything now
  keeps that marked message and a failed outcome with a readable reason.
  Reloading a conversation also no longer shows a "no answer provided"
  notice twice when the stopped turn had nothing else in it.
