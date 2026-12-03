### Changed
- **A per-reader report that opens in one request now shows the verification chip** of its approved metrics
  and certified queries, filtered numbers included, when the `artifact_live_direct` switch is on. The chip is
  the one a refresh shows for the same reader: the data's age, a changed or remote source, rows narrowed by
  access policies, a missing or failing certification check and a lock to an earlier definition all count,
  and the approval and the certification are checked again after the number was computed. A number whose
  approval or certification was revoked meanwhile is withheld. *Check numbers* stays hidden on such a report.
  See [Artifacts](/documentation/artifacts).
