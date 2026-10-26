### Fixed
- **Profiling a wide table with millions of rows no longer pushes the profiler
  worker toward the container's memory limit.** On a 17.4M-row, 104-column
  test table the worker peaked at 3.9 GB RSS in a 4 GiB container; it now
  peaks at 1.3 GB.
  - The sample uses Bernoulli sampling instead of a 500,000-row reservoir, so
    its size is now approximate (about `profiler.sample_size` rows).
  - Distinct counts and numeric statistics run in batches of 16 columns, with
    one `quantile_cont` call per column.
  - The DuckDB session has a 1 GB memory limit and spills to a per-run
    directory under `STATE_DIR/duckdb-tmp`. That directory is removed when the
    worker exits, including after a timeout.
- **The profiler now reads the `profiler:` settings from the instance's
  writable `instance.yaml`**, not only from the static `config/instance.yaml`,
  which fleet instances do not have. Until now those instances always used the
  built-in defaults. An invalid `sample_size` is logged and replaced with the
  default.
