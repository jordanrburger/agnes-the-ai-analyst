### Added
- **Choose whether session analysis failure reports go to the support tracker.** The new setting
  **Send session analysis reports to support** (`support.session_analysis_reports`) under Integrations ›
  Advanced › Support takes `auto` (the default and the old behaviour: kept on the instance while super admin
  mode is on, sent otherwise), `send` or `withhold`. Reports filed from a transcript or audit log page are not
  affected.

### Fixed
- **Triage no longer leaves a report with a support tracker that will not take it.** A report the tracker
  would refuse (withheld from it, the tracker not configured, filed before the cutover) is no longer offered
  to triage's model as a support tracker report, and a held report routed there after its answer goes to the
  coordinators instead, with the reason in its history. Before, it sat assigned to the tracker, never filed.
