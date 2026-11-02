import { test, expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { loadManifest, loadSpaRoutes } from './lib/manifest'
import type { PageEntry } from './lib/manifest'
import { installClock, installReturningReader, gotoSettled, runSeed } from './lib/render'
import {
  A11Y_TAGS,
  RECORD,
  RECORDED_REASON,
  keyOf,
  loadAllowlist,
  sameRuleCounts,
  saveAllowlist,
  violationKeys,
} from './lib/allowlist'
import type { AllowEntry } from './lib/allowlist'

const manifest = loadManifest()
const allowlist = loadAllowlist()
const spaRoutes = loadSpaRoutes().filter((r) => r.spa)
const spaPaths = new Set(spaRoutes.map((r) => r.path))
const recorded: Record<string, { id: string; target: string; reason: string }[]> = {}

/** Render `path` (a concrete path — the caller has already run any seed) under `entry`'s
 *  settings and return its WCAG findings, one per (rule, node). */
async function auditPage(page: Page, entry: PageEntry, path: string) {
  await installClock(page, entry, manifest)
  await installReturningReader(page)
  await gotoSettled(page, path, entry)

  // `setLegacyMode` is load-bearing, not a compatibility knob. The default
  // runPartial path walks into EVERY child frame, and a frame sandboxed without
  // `allow-scripts` — /admin/news's `srcdoc` news preview — can never run the
  // injected axe, so `analyze()` waits on a reply that never comes: not slow,
  // hung (unchanged after five minutes). Legacy mode runs `axe.run()` in the
  // main frame and tests same-origin frames only, which drops nothing we own:
  // an opaque-origin sandbox and a third-party video embed are the only
  // cross-origin frames here, neither auditable nor ours to fix. The iframe
  // ELEMENT stays in scope either way, so `frame-title` still fires on it —
  // excluding the frame instead would have silently swallowed that finding.
  const results = await new AxeBuilder({ page }).withTags(A11Y_TAGS).setLegacyMode(true).analyze()
  return violationKeys(results)
}

// Serial under RECORD, and not only for ordering: the recording pass rewrites the WHOLE
// allowlist from one `afterAll`, which runs once per worker. Split across workers, each
// worker would save its own share and the last writer would win, so pages audited elsewhere
// would lose their freshly measured findings. Serial mode at file scope keeps the pass in a
// single worker -- and the write below re-reads the file so a future `parallel` here would
// merge rather than truncate.
test.describe.configure({ mode: RECORD ? 'serial' : 'parallel' })

test.describe('a11y: WCAG 2.1 AA per page', () => {
  for (const entry of manifest.pages) {
    test(`${entry.path}`, async ({ page }) => {
      // Record an EMPTY finding set for a skipped page so a page that later gains a `skip`
      // has its stale entries dropped: the per-page stale check below never runs on a skipped
      // test, so without this they would survive every re-record unnoticed.
      if (RECORD && entry.skip) recorded[entry.path] = []
      test.skip(Boolean(entry.skip), entry.skip)
      const path = await runSeed(page, entry, manifest)
      const found = await auditPage(page, entry, path)
      const allowed = allowlist.pages[entry.path] ?? []

      if (RECORD) {
        recorded[entry.path] = found.map((v) => ({
          id: v.id,
          target: v.target,
          reason: allowed.find((a) => keyOf(a) === keyOf(v))?.reason ?? RECORDED_REASON,
        }))
        return
      }

      const allowedKeys = new Set(allowed.map(keyOf))
      const foundKeys = new Set(found.map(keyOf))
      const unexpected = found.filter((v) => !allowedKeys.has(keyOf(v)))
      const stale = allowed.filter((a) => !foundKeys.has(keyOf(a)))

      const reKeyedByFlip =
        spaPaths.has(entry.path) && allowed.length > 0 && sameRuleCounts(allowed, found)
      const flipHint =
        `${entry.path}: every recorded finding moved to a new selector while the per-rule ` +
        'counts stayed identical — the React shell re-keyed this baseline, it did not regress it. Re-record ' +
        `this page alone: AGNES_A11Y_RECORD=1 pnpm --dir web exec playwright test a11y --grep "${entry.path}" ` +
        '(every other page keeps the entries it has), then commit the diff.'

      expect(
        unexpected.map((v) => `${v.impact} ${v.id} @ ${v.target}: ${v.help}`),
        reKeyedByFlip
          ? flipHint
          : `${entry.path}: new accessibility violations — fix them; the allowlist only shrinks`,
      ).toEqual([])
      expect(
        stale.map(keyOf),
        reKeyedByFlip
          ? flipHint
          : `${entry.path}: allowlist entries that no longer fire — remove them from web/gates/a11y-allowlist.json`,
      ).toEqual([])
    })
  }
})

test('a11y: allowlist only names pages this gate audits', () => {
  // Not under RECORD: this test reads the allowlist as it stands on disk, but the
  // recording pass has not written yet (afterAll does), so it would report exactly
  // the orphans that pass is about to drop — a red gate for work already done.
  test.skip(RECORD, 'the recording pass drops orphaned entries; nothing to report')
  // Skipped pages count as unknown: their per-page test never runs, so the stale check
  // above cannot reach their entries and only this test can report them.
  const audited = new Set(manifest.pages.filter((p) => !p.skip).map((p) => p.path))
  const orphans = Object.keys(allowlist.pages).filter((p) => !audited.has(p))
  expect(
    orphans,
    'allowlist pages this gate no longer audits (gone from pages.json, or now skipped) — remove them',
  ).toEqual([])
})

test.afterAll(() => {
  if (!RECORD) return
  // Reconcile against the manifest rather than merging over the old allowlist: a page REMOVED
  // from pages.json never gets a `recorded` key, so spreading the old pages first carried its
  // findings through every re-record and only a hand edit could ever clear them — while the
  // orphan test above, which is the thing that reports them, is skipped during recording.
  // A page still in the manifest whose test did not run (a `--grep`-filtered pass, an
  // interrupted one) keeps what it had: that baseline was measured, just not re-measured now.
  // Read what is on disk NOW rather than the snapshot this worker loaded at import: a page this
  // pass did not re-measure keeps whatever the file holds, including a baseline another writer
  // recorded since. Orphan-dropping is unaffected — it is keyed on manifest membership, not on
  // what was measured.
  const onDisk = loadAllowlist()
  const pages: Record<string, AllowEntry[]> = {}
  for (const entry of manifest.pages) {
    const entries = recorded[entry.path] ?? onDisk.pages[entry.path]
    if (entries) pages[entry.path] = entries
  }
  saveAllowlist({ pages })
  console.log(
    `recorded a11y baseline for ${Object.keys(recorded).length} pages → web/gates/a11y-allowlist.json`,
  )
})
