### Added
- **Memory checks can run for knowledge kept for one group.** With the new
  `memory_group_checks` switch (**Check knowledge kept for one group**, off by
  default) a proposal or applied memory item shared with a group is checked as
  that group's members see it, whichever group settings are on, instead of
  ending **Couldn't check**. A group that was deleted or has no members is never
  checked as everyone: its proposals wait for a person with **Couldn't check:
  the group it is shared with was deleted or has no members**, and are checked
  again once someone is in the group.
