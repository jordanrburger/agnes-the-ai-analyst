### Changed
- **The sign-in of `agnes auth login` and of the iPhone app can read your own Recently opened list.**
  `GET /api/me/recent-artifacts` (and so `agnes artifact recent`) accepts that sign-in, with the read
  surface it has; clearing, removing an entry and the retention setting still refuse it. Other tokens
  limited to your stack are refused as before.
