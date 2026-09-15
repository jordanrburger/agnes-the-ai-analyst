### Added

- "Next run" now resolves for `cron` schedules, not just `every Nm` / `daily
  HH:MM`. It used to be blank for them — which was the right call while nothing
  displayed it, and the wrong one for a schedules view, since `cron` is the form
  the agent builder's own placeholder suggests.

### Internal

- `src/scheduler.py` gains `_next_cron_occurrence`, the forward twin of the
  existing `_is_cron_due` backward walk, built from the same field parser and
  date matcher so an estimate can never name a day the dispatcher would not
  fire on. Display only, like everything `next_due_at` returns.
