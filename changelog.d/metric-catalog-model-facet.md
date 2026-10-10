### Changed
- The metric list at `/semantic-layer?tab=all_metrics` now redirects to the Metrics page, keeping the search term and any model, domain or source filter. Metrics can be narrowed by **Model** there, in `agnes catalog --metrics --model` and in the `metrics_list` tool, and a metric's detail shows its SQL variants, filters and validation.

### Fixed
- The metric contract no longer carries a VARCHAR/TEXT length check that could never run.
