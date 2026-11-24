### Added
- **Admin › Session analysis can show how often Brain definitions are used and
  accepted.** With the `brain_use_metric` switch on, session analysis records
  which Brain definitions each conversation got (metrics and glossary entries the
  agent looked up, organisation memory items it found, cited or was given) and,
  in the same facet call, whether each applied, was used and showed a problem.
  **Brain definitions used and accepted** is the share of conversations with an
  applying definition where one was used without a problem, the task succeeded
  and the user did not react negatively; the ops export sends the daily counts
  as `brain_use_daily`. Off by default; no extra model call and no backfill. See
  `docs/session-analysis.md` → *Brain definitions used and accepted*.
