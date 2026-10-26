### Fixed

- **A Keboola sync that extracted every table no longer reports itself as failed.** The extractor
  subprocess now leaves with `os._exit` right after it prints its result, so a crash or OOM kill
  while the Keboola DuckDB extension tears down at interpreter exit can no longer turn a finished
  extraction into `Extractor FAILED (exit -11)` / `(exit -9)` and a red `data-refresh` job. The
  extractor also detaches every Keboola alias it attached, including a named connection's
  `kbc_<id>` alias.
