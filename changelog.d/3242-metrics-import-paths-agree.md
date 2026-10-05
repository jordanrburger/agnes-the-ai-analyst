### Fixed
- **A metric created through `POST /api/admin/metrics` can no longer be stamped
  `yaml_import`.** The endpoint always records `manual` and refuses a request
  that carries `source` (422), so a hand-created metric can no longer fall into
  the scope `agnes admin metrics import --prune` deletes from.
- **The REST metric upload and the CLI import now accept the same YAML.** A
  metric with no `category:` takes the directory of the uploaded filename
  (`revenue/mrr.yml`), as the CLI takes its directory name, instead of the
  upload answering 400.

### Changed
- **`agnes admin metrics import` works against a remote instance.** It goes
  through `POST /api/admin/metrics/import` when a server and token are
  configured (`--scope server|local|auto`, default `auto`; `--scope local` keeps
  the direct database write on the server host). `--dry-run`, `--prune` and
  `--source-ref` work on both routes, and the upload endpoint gains `mode`,
  `dry_run`, `prune` and `source_ref` form fields (`prune` and `source_ref`
  need `mode=directory`, which stamps `yaml_import`; the default `mode=upload`
  still stamps `web_upload`). Prune deletions made through the API are audited
  as `metrics.prune`.
- **YAML files the import does not read are reported.** Top-level `*.yml` files
  and files nested deeper than `<dir>/<category>/<name>.yml` were skipped
  without a message; the CLI now lists them on stderr and the upload response
  returns them under `skipped`.
