### Internal

- New dev-agent skill `agnes-feedback-triage`: turning a channel of user
  reports into tracked work — verify against `main` before filing, deduplicate
  by mechanism, sort by who can close it, and treat "merged" and "delivered" as
  different states. Written after a sweep where 11 of 15 reported problems
  turned out to be already fixed on `main` and never shipped.
