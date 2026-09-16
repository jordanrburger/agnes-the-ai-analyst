### Added
- **Two delivery channels, named after their cadence: `rapid` and `daily`.**
  Pin `image_tag = "rapid"` to follow every `main` merge, or
  `image_tag = "daily"` to upgrade once a day: `promote-daily.yml` copies the
  build `:rapid` holds at 05:00 UTC to `:daily`, and
  `source_tag=stable-YYYY.MM.N` rolls `:daily` back. `:stable` keeps moving
  with `:rapid` for instances already pinned to it, and `:standard` keeps
  moving with `:daily` for instances already pinned to it; `stable-YYYY.MM.N` still
  names a build, not a channel. The Artifact Registry mirror carries `daily`
  and CalVer tags, not `rapid`. See `docs/RELEASING.md`.
- **`GET /api/version` reports `delivery_channel` and `build_tag`.** A
  deployment's `.env` sets `AGNES_TAG` to the channel it follows, so the
  long-standing `channel` field (baked at build time) says `stable` on both
  channels and `image_tag` says which channel is followed. `build_tag` is the
  immutable tag of the running build, from the new `AGNES_BUILD_TAG` build arg.
