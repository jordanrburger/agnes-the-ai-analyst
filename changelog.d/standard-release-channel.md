### Added
- **Standard release channel.** Pin `image_tag = "standard"` to upgrade an
  instance once a day at midnight America/New_York instead of on every
  `main` merge; the default `stable` pin (rapid channel) is unchanged. The
  new `promote-standard.yml` workflow moves the `:standard` tag daily and
  accepts `source_tag=stable-YYYY.MM.N` to roll it back. See
  `docs/RELEASING.md`.
