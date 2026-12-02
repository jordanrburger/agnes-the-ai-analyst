### Fixed
- **A Brain page no longer collects facts about other subjects.** Without Brain
  autopilot, a fact whose subject had no page was put into the nearest page of
  its area, and small pages were merged into the biggest one nearby, so a page
  such as "Churn definitions" could end up holding warranty, payment-terms and
  data-use rules. Every instance now keeps one subject per page; a fact whose
  subject has fewer than three facts waits on the General page. Pages filed the
  old way are checked once after the upgrade: facts about another subject than
  the page's title are filed again where they belong.
