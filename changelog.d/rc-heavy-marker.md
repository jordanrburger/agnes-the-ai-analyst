### Internal
- Register `heavy` as a pytest marker for `tests/remote`: the near-limit uploads and the largest sample tables carry it and run only with `AGNES_RC_VOLUME=heavy`. A default run lists them as skipped with that reason, and `-m heavy` selects just them.
