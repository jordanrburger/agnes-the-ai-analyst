### Internal

- New `feedback-*` batch labels must have a name of the form `feedback-<mon><yy>`
  and a description of the fixed shape `<Client|Pilot|User|Internal> feedback
  round-up, <Month> <YYYY>`, so a label description can no longer name a
  person, client or instance. `scripts/backlog/sync_labels.py` refuses any
  other shape, the three existing batch labels are exempt, and that exemption
  list can only shrink. The `agnes-feedback-triage` skill now creates batch
  labels only through `labels.yml` and `sync_labels.py`.
