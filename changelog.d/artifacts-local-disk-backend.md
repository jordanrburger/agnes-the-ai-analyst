### Added
- **Artifacts can keep their files on a local disk on a single-host
  instance.** Set `artifacts.object_store.backend: local` (and optionally
  `artifacts.object_store.root`, default `${DATA_DIR}/artifacts-store`) to
  store artifact blobs as files instead of in an S3-compatible bucket: no
  bucket, keys or object-store service needed. Every api and worker container
  must mount the same volume, back it up together with Postgres, and raw
  downloads always stream through Agnes. Writes are atomic and keys cannot
  escape the root. See `docs/artifacts.md` → *Local-disk backend*.

### Changed
- **Artifacts garbage collection reads object age through the object-store
  interface** and reports how many unreferenced objects it kept because their
  age was unknown (`skipped_unknown_age` in the `artifact.gc` summary). An
  unknown backend in `artifacts.object_store.backend` now refuses to boot with
  a clear message.
- **The artifacts reconcile job removes abandoned partial uploads** (hidden
  `.part` files left by a crash) from a local-disk store once they are older
  than the grace period (at least an hour).
