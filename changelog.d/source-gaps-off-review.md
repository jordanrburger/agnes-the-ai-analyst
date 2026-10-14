### Changed
- **Source gaps no longer reach the Review queue as memory proposals.** When
  the improvement agent draws a proposal from a source gap (a documented data
  source found wrong or silent in conversation), it now lands on the
  `/admin/improvement/source-gaps` tab under "Found in conversations", where an
  admin can open or dismiss it. Review keeps only what people taught or
  corrected, "Suggest for everyone" captures and Kai notes. On upgrade, open
  proposals whose only evidence is source gaps move from Review to that tab
  (dismissed ones move too, so they keep holding back reworded repeats),
  and source-gap evidence no longer counts toward the support that lets a
  memory proposal be approved automatically.
  `GET /api/memory/proposals?target_kind=source_gap` and
  `agnes admin memory proposals list --target source_gap` list them.
