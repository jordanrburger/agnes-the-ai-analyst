### Added
- Numbers on an artifact page can say which result cell they show: `Agnes.bind(el, name, key, {field, key_field, format, result})`, and KPI cards and tables mark their values themselves. `Agnes.trace()` lists the bound numbers a page shows, without raw values.
- `artifact_render`, `agnes render --trace` and `POST /api/render-jobs` can trace a render (`trace`, optional `selector`): each visible bound number with the text the render browser itself read from the screen, read again by the server for you on every read of the job and marked verified, mismatch or unverified. The job keeps no raw values, so access you lose later removes them.
- A Pick on a bound number in Ask Agnes now carries the cell it shows; the server reads that cell as the reader and says whether the number on screen matches it.

### Changed
- A Pick on a bound table cell orders the query's rows by its key column only, no longer by any cell equal to the key.
