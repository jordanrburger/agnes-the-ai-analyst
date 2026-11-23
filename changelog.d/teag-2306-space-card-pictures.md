### Changed
- **Space cards show their artifacts' pictures, and the Artifacts grid loads
  pictures as you scroll.** With `artifact_static_previews` on, each sheet in a
  Space's folder card shows that artifact's cover when it has one you may see; an
  artifact without one keeps its titled sheet. The sheets come from the same
  cached picture bundles as the other cards, and a Space that has a card copy of
  its cover takes it from them too, so it no longer downloads its cover
  separately. The grid now asks only for the
  pictures of cards on screen and one row ahead, in small batches that stay the
  same on reload, and fetches the rest as you scroll. `GET /api/artifacts` adds
  `space_preview_items` (`{id, title, thumb}`) next to `space_preview`.

### Fixed
- **The render settings can be changed live.** `render` (render limits and
  `render.previews.*`, such as `backfill_per_hour`) is now accepted by
  `/admin/server-config` and `agnes admin config apply` and applies without a
  restart; before, both ignored the section as non-editable.
