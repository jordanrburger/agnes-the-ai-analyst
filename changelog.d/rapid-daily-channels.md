### Added
- **Delivery channels are named after their cadence: `rapid` and `daily`.**
  `:rapid` moves on every `main` merge, `:daily` once a day at 05:00 UTC.
  `:stable` keeps moving with `:rapid` for instances already pinned to it, and
  the `stable-YYYY.MM.N` tags still name a build rather than a channel. See
  `docs/RELEASING.md`.
- **`GET /api/version` reports `delivery_channel` and `build_tag`.** A
  deployment's `.env` sets `AGNES_TAG` to the channel it follows, so the
  long-standing `channel` field (baked at build time) says `stable` on both
  channels and `image_tag` says which channel is followed. `build_tag` is the
  CalVer tag of the running build, from the new `AGNES_BUILD_TAG` build arg.
