### Changed
- **The macOS app is now one download per kind of Mac, roughly half the size.**
  The **macOS app** block on `/how-it-works#cli` offers **Apple Silicon (M1 and
  later)** and **Intel** buttons, each with its own copy of the CLI. Browsers
  that can tell which chip the Mac has (Chrome, Edge) put the matching button
  first; Safari and Firefox show both equally. A **light version** without a CLI
  is offered as a secondary link for people who already have one. `agnes desktop
  download` picks the package for the computer it runs on (an Intel CLI running
  under Rosetta on Apple Silicon gets the Apple Silicon app), with `--lite` for
  the light version and `--arch arm64|x86_64` to download for another Mac. If an
  app is opened on the wrong kind of Mac it now says which version to download,
  or to open it without Rosetta, instead of calling itself damaged.
  `GET /api/desktop/macos/latest` gains `variants`; its existing top-level fields
  now describe the light package, and `Agnes-<version>-macOS.zip` keeps working
  and serves it, so CLIs that predate the change still download.

### Internal
- `clients/macos/scripts/package-app.sh` builds the Swift app and the CLI
  runtimes once and produces three zips, `Agnes-macOS-arm64.zip`,
  `Agnes-macOS-x86_64.zip` and `Agnes-macOS-lite.zip`, each signed and
  smoke-tested on its own (`smoke-cli.sh --expect`), described by the `variants`
  of `Agnes-macOS.json`. `scripts/ci/check_desktop_dist.sh` verifies all three
  digests and sizes before an image carries the app.
