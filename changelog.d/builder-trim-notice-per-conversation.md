### Fixed
- **The "this conversation got long" notice stays with its own conversation.**
  In the builder, one flag was shared by the Skill, Plugin and Agent template
  conversations, so a long skill conversation trimming its history raised the
  notice over whichever conversation was open when the reply landed — and the
  skill's own pane lost it on the way back.
