### Fixed
- **Session topic clustering could end up with two "active" runs at once**
  (e.g. after two overlapping fits — an automatic tick and an operator-
  triggered refit, or a stale-lease retry racing the original run), which
  made which set of topics was actually being served ambiguous. Completing a
  clustering run now runs at the `SERIALIZABLE` isolation level with a bounded
  retry, so Postgres itself catches the race and only one run ever ends up
  active.
