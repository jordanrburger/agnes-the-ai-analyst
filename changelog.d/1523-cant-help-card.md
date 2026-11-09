### Added
- **The chat says plainly when it can't help, behind the `quick_choices` switch.** With it on, the agent states why in
  one sentence (as `cant_help:` in its `sources` block, returned as `sources.cant_help` on the live answer and on
  history reads) and offers at most two next steps. The web chat shows them as a "Can't help" card where **1** and **2**
  send a step.
