### Fixed
- **Memory proposals that were judged "checks cannot run as a group" before
  checks reached every memory domain now get checked.** On 14 October, memory
  checks were widened to proposals in any memory domain, including domains
  shared only with a staff group. Proposals judged before that kept their
  `unverified` / `audience_not_checkable` verdict and waited for a person,
  even under `approval_policy: auto`, though they were addressed to everyone.
  The check run now looks at such verdicts on every tick and re-queues a
  proposal that can now be checked, at most three per tick. A proposal shared
  with a group still waits for a person, and its check label now says so:
  "it is shared with a group, and checks run only as everyone". A proposal
  or item whose every memory domain was deleted ends with its own reason,
  `domains_deleted` ("every memory domain it names was deleted"), and an item
  in no domain ends `no_domain` ("it is in no memory domain"), instead of the
  group text.
