### Added
- **Open questions now go to the person most likely to know the answer.** Behind the rollout switch
  `memory_question_routing` (off by default), a daily job asks each open knowledge question, most-asked and oldest
  first, of one person: the owner of a metric the question names, then someone who taught or corrected Agnes on
  its Conversation Topic, then the curators of its domain, then an admin. They get an inbox item with Answer, Not
  me and Dismiss, plus the questions worded like it to tick as the same question; ticked look-alikes are merged
  before the answer, so one answer closes them all. Nobody gets more than three asks a week, Not me passes the
  question on, and an ask nobody settles expires after a week; while asks are on, the admins' "nobody has answered"
  notice counts only the questions nobody is being asked, directly or as a look-alike shown under one. A person
  is asked one of two look-alikes and sees the other under it, so a repeat costs one ask. Answers go through the usual proposal, checks and approval policy. `agnes memory
  asks` lists and settles them from the CLI. While the switch is on, a suggested domain that clears a confidence
  bar reaches its curators without an admin confirming it (`corporate_memory_v2.question_domain_coverage` and
  `question_domain_margin` set the bar), and `agnes admin memory pipeline` shows a line with
  last week's asks: asked, answered, not-me, dismissed and expired.

### Changed
- **`agnes admin memory questions list` says how many questions there are.** It ends with "showing 50 of 156",
  from the new `total` on `GET /api/memory/open-questions`, so a full page no longer reads as the whole list.
