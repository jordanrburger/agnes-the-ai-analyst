### Fixed
- **Chatting with your personal artifact agent no longer fails with an engine
  error.** The agent is now created without a model pin, so a chat with it uses
  the instance's default model; background wakes always use the
  `personal_agent.model` setting and are never blocked by a model the owner
  pins later. Migration `0329_pa_undecided_wakes` removes the pin from existing
  personal agents that still carry the value provisioning wrote.
- **The personal artifact agent no longer re-sends a message staged by a wake
  that crashed.** A retry drops what the earlier wake staged and judges those
  changes again.
- **One change is no longer messaged twice in one wake.** A message that names
  a change an earlier message of the same wake already covers is dropped; its
  other changes are judged again on the next wake.
- **A batch the agent cannot decide no longer blocks newer changes forever.**
  After two undecided wakes the remaining changes are counted as not worth a
  message in the daily digest, where a missed one can be reported, and the
  agent moves on.
- **The personal artifact agent no longer repeats a change it already told you
  about.** Each wake now sees the messages it sent you in the last seven days
  (only those about artifacts you can still read) and mentions only what is new.
