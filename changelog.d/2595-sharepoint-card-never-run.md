### Fixed
- **A file source with a finished crawl behind it no longer reads "Never run"
  on `/admin/data-sources`, and the card now shows when it last ran.** The
  card's status chip had exactly one healthy rung and it required both a
  completed run *and* a scheduled next one — but the instance-wide crawl
  cadence (`extraction.schedule`) ships empty, so on a stock instance that
  rung was unreachable and every SharePoint connection fell through to
  "Never run" no matter how many crawls it had completed (reported against a
  connection with 292 279 files indexed and an 805 143-fact graph built out
  of them). Whether anything will re-run the crawl is a separate question,
  and it is still answered where it belongs, on the Crawl-schedule panel's
  own "Next run: not scheduled." line.

### Added
- **A `Last run` tile on the SharePoint source card**, giving a file source
  the freshness cell every other source card already had ("Sync ✓ 6 min
  ago"). It is server-rendered from the connection's newest extraction run —
  one batched query for the whole page — so the card is right on first paint
  instead of depending entirely on the live status poll, which a background
  browser tab never runs. The live poll still refreshes it, through the same
  formatter, and the chip reads the same server-rendered run when no poll has
  landed yet: a failed last run says `Failed`, an open one says `Running`,
  and a connection that genuinely never ran still says `Never run`. A run
  whose worker died without finalizing it — the row sits at `running`
  forever — reads `Stalled` rather than live work, by the same
  checkpoint-age rule the status endpoint already applies, and the state
  chip now honours that verdict wherever it comes from instead of drawing
  a live chip beside a red `Last run`.
