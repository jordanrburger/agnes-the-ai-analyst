### Fixed

- `/admin/users` no longer renders "Failed to load people: AgnesIdentity is
  not defined" instead of the people table. The shared avatar and timestamp
  helpers (`identity.js`, `datetime.js`) were loaded with `defer`, but pages
  call them from inline `<script>` blocks whose `fetch` can resolve before a
  deferred script has run — so whether the page worked depended on how fast
  the API answered. Both are now loaded blocking. The same race silently left
  `/admin/adoption` with no table at all (its `.catch()` swallowed the error)
  and would have thrown on `/admin/users` again for any account with a last
  pull time. `tests/test_inline_scripts_do_not_race_deferred_globals.py`
  fails on any shared global that an inline page script reaches while it is
  deferred.
- Each row's active toggle on `/admin/users` now carries its own accessible
  name. The switch is a label-less slider, so a screen reader announced every
  row's toggle identically; the name now names the person it belongs to.

### Internal

- `/admin/users` is gated by the pixel-parity gate again — the skip existed
  only to describe this defect — and joins the a11y baseline. Unskipping it
  surfaced 19 findings: the toggle above was fixed at source, and the
  remaining 18 are the paper theme's known muted-text and primary-colour
  contrast tokens, recorded in `web/gates/a11y-allowlist.json` with the same
  reasons the rest of the baseline gives them.
