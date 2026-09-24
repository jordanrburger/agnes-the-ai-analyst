### Internal

- Frontend parity gates: the selftest now compares two renders of a page in a new `'exact'` compare mode (pixelmatch `threshold: 0`, anti-aliasing counted) at zero tolerance, instead of borrowing the legacy comparison's perceptual settings and `maxDiffRatio`. Two renders of one page are identical or the live element is masked; `maxDiffRatio` now applies only to the React-vs-Jinja comparison.
- Two sources of noise the perceptual compare had been hiding are fixed rather than tolerated: Chromium is launched with `--disable-partial-raster` (tile reuse rasterized anti-aliased curves one LSB apart at random), and the pre-auth version badge plus `/admin/sync`'s `Updated <wall clock>` readout are now masked as the live elements they are.
