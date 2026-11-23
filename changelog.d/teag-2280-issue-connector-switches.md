### Changed
- **Issue Connectors and automated answers need no switch.** An admin registers
  a connector with `agnes admin issue connector create`, and with triage on,
  `--answers-first` makes it answer each report before it reaches its
  responder. A connector registered while a switch was off starts working on
  upgrade: turn off one whose program is not running with
  `agnes admin issue connector update <name> --disabled` first.

### Removed
- **Two rollout switches:** `issue_connectors` and `issue_answer_first`. A
  leftover key of theirs in `instance.yaml` is ignored and hidden in the server
  configuration; send `null` to remove it.
