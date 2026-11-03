### Fixed
- **The Knowledge Graph quality report's evidence sample now finishes usefully on Claude 5 models.** Replies were cut off at too low a token limit, which left many Claims without an answer, and a run that reached its cap never got to the last types. Replies now have room, cut-off replies are counted on their own, and Claims are judged across types in rotation. The whole-graph rate is withheld when too much of the sample went unanswered, and the cost estimate now reflects real output.

### Added
- **`--judge-model` chooses the model for `scripts/facts_quality_report.py --judge`:** a tier or a model id, printed before the first call.
