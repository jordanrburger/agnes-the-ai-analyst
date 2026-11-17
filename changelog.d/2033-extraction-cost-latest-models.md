### Fixed
- **The graph extraction cost on the admin extraction page and `GET /api/graph/ingest/runs` now covers every current model.** The
  instance-wide total used its own price list from 2026-08-31, which knew none of the Haiku 4.5 or 5.x models, so the
  total left those runs out. It now uses the same price table as every other cost surface, with cache read and write
  tokens priced at their real rates. A run on a model the table does not know is priced at the most expensive
  general-purpose tier, as elsewhere. The estimate is at synchronous rates, so a batch run shows twice its real cost.

### Changed
- The example model ids in the admin settings help, the admin guide and `agnes admin sessions --help` name the latest
  models, and the model list offered to an admin lists Fable 5.2 instead of 5.1.

### Internal
- `scripts/verify_syncmap.py` blocks a Claude model id in shipped code that is not one of `CURRENT_CLAUDE_MODELS`.
