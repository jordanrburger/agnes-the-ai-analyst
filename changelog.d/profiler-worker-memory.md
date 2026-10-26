### Fixed
- **Profiling a wide table with millions of rows no longer gets the profiler
  worker OOM-killed.** On a 17.4M-row, 104-column table the worker peaked at
  3.9 GB RSS inside a 4 GiB container. It now peaks at 1.2 GB. The sample is
  drawn with Bernoulli sampling instead of a 500,000-row reservoir. The
  per-column statistics run in batches of 16 columns, with one `quantile_cont`
  call per column. The DuckDB session gets the shared 1 GB cap with disk spill
  to `STATE_DIR/duckdb-tmp`. The sample size is now approximate (about
  `profiler.sample_size` rows).
- **The profiler now reads the `profiler:` settings from the instance's
  writable `instance.yaml`**, not only from the static `config/instance.yaml`,
  which fleet instances do not have. Until now it always used the built-in
  defaults there.
