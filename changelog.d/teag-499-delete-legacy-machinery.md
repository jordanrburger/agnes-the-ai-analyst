### Internal
- The `/_legacy` twin machinery is gone now that no page has a twin: the
  `chrome_path` Jinja global (`app/web/legacy_mirror.py`), the `legacy` key of
  `route` records, the `mirror` and `staged` records in `web/pages/`, the
  `frontend-mirror:` edit hook, the pixel and structural parity gates
  (`parity.spec.ts`, `structure.spec.ts`, the `gates:parity` and
  `gates:structure` scripts, `masks`, `maxDiffRatio`, `globalMasks` and
  `skipParity` in the gate manifest) and the a11y gate's twin pass. The a11y,
  layout and guard gates are unchanged.
- The unused `macros/_connect_banner.html` and `macros/_stack_card.html` are
  deleted, with the `cover_w` and `has_cover_variant` Jinja filters only the
  stack card used.
