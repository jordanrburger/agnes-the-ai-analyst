# UI probe baseline, 18 Nov 2026

Raw measurements behind the P5 (UI speed and polish) baseline. They come from
the prototype `smooth_probe.py`, which `scripts/dev/ui_probe.py` replaced. The
two scripts write different JSON, and two timings are defined differently:
`ui_probe.py` leaves out long tasks that start before first paint from total
blocking time, and its settle waits for the page to be quiet now instead of
stopping at the first quiet gap. Compare `tbt` and `settle` with a `ui_probe.py`
run only as a trend; the other metrics compare one to one.

## Where and how it was measured

- Commit `45deaa735f` on `main`, a local instance with an empty data dir started
  by the `verify-agnes-app` skill, headless Chrome through Playwright.
- Widths 1440, 768 and 375 px (viewport heights 900, 1024 and 812).
- One warm-up load of `/home` before the measured loads.
- Each page × width cell is the median of its loads; the loads themselves are
  kept under `runs`. Each page also has one load at 1440 px with 4× CPU
  slowdown (`"cpu": 4`, no median).

| File | Pages | Loads per cell | Records |
|---|---|---|---|
| `baseline-1run.json` | 13 (includes `/workflows`) | 3 | 52 |
| `baseline-5runs.json` | 12 | 5 | 48 |

The plan quotes `baseline-5runs.json`.

Not every path is the page it names. `/workflows` showed the not-found page
("This page doesn’t exist") with `errorText: false`, so its numbers describe
that screen; the 5-load run drops it. `/catalog`, `/data-packages` and
`/marketplace` redirect to `/library`, and `/settings` to `/settings/profile`.

## Fields

Times are milliseconds from navigation start.

- `ttfb`, `fcp`, `lcp`: time to first byte, first contentful paint, largest
  contentful paint. `lcpEl` names the LCP element.
- `settle`: the last DOM mutation, API response or React commit before the
  first gap of more than 1 s between them.
- `cls`, `shifts`: cumulative layout shift and the number of shift entries.
- `tbt`, `longtasks`, `loafMax`: total blocking time, long tasks, the longest
  long animation frame.
- `commitsToSettle`, `commitsIdle`: React commits before settle and after it.
- `mutBatches`: DOM mutation batches.
- `busyPeriods`, `busyFlashes`, `busyTotal`: periods with a loading indicator
  (skeleton, spinner, `aria-busy`, progress bar) on the page, the periods
  shorter than 300 ms, and their total time.
- `apiCalls`, `apiDone`: API requests and the time the last one finished.
- `jsN`, `jsKB`, `cssKB`, `totalKB`: script count and transferred sizes.
- `overflowX`: horizontal overflow in px. `dom`: element count.
- `path`, `h1`, `errorText`: the final URL (some pages redirect to Library),
  the page heading, and whether an error text was shown.

## Reproduce

```bash
python3 docs/qa/ui-probe-2026-11-18/smooth_probe.py http://127.0.0.1:9100 out.json /home,/library,/chat 5
```

Arguments: base URL, output file, comma-separated paths, loads per cell.
