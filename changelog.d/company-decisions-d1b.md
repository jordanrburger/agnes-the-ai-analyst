### Added
- **A Decisions page.** Behind the `company_decisions` switch (Postgres-only), `/decisions` lists the
  decisions you can see, by status, with a filter box. A decision's page shows who decided
  it, its rationale, what it replaced and when it was recorded, confirmed or reaffirmed, and offers the
  actions you may take: the named decider confirms or rejects a decision recorded in their name, the
  recorder withdraws a pending one, and decision owners reaffirm a decision with a next review date, retire
  it with a reason or supersede it. Only people with decision rights see the owner actions and the Record a
  decision link: `/api/decisions` now returns `can_manage` on each decision and the caller's
  `decision_domain_ids` on the list.
- **A form to record or supersede a decision.** `/decisions/new` records a decision, naming another person
  as decider when they made the call, or supersedes an existing one, keeping its memory domain unless you
  choose another. A person who is not an admin chooses from the memory domains they hold decision rights on.
  Superseding with another decider now requires that decider to hold decision rights on the replaced
  decision's domain too, so a replacement that could never be confirmed is refused up front. The
  "Company decisions" guide page explains the Decisions page.
