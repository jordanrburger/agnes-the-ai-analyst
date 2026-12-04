### Added
- A number pinned to Home from a hosted app can now show history: when the app's view or read-only action answers one row per period (`period` and `value`), the tile charts the latest 12 periods and compares the newest with the one before. One-row numbers work as before. A metric can declare `"shape": "series"` in `agnes-config/views.json`, and **Add numbers to Home** then says "Shows history" on it.
- **Add numbers to Home** now shows the last known value on the card of an app number that is already on Home, instead of a dash. It reads the value Home stored and never asks the app.
- The data app builder reference now has recipes for Home numbers: a group figure, a trend, a running total and a count, and why a per-entity view shows "Couldn't load".
