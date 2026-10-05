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
  countByRule,
  keyOf,
  loadAllowlist,
  nodeSignature,
  sameRuleCounts,
  saveAllowlist,
  violationKeys,
} from './lib/allowlist'
import type { AllowEntry } from './lib/allowlist'

const manifest = loadManifest()
const allowlist = loadAllowlist()
/** Routes already flipped to React. Empty until the first `spa: true` lands in web/spa-routes.json. */
const spaRoutes = loadSpaRoutes().filter((r) => r.spa)
const spaPaths = new Set(spaRoutes.map((r) => r.path))
const legacyPairs = spaRoutes.filter((r) => r.legacy)
const recorded: Record<string, { id: string; target: string; reason: string }[]> = {}

/** Render `path` (a concrete path — the caller has already run any seed) under `entry`'s
 *  settings and return its WCAG findings, one per (rule, node). */
async function auditPage(page: Page, entry: PageEntry, path: string) {
  // Clock only — never `preparePage`: its masks set `visibility:hidden`, which removes the masked
  // regions from the accessibility tree and would silently exclude them from the axe audit.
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

      // The day a route flips to React, both lists fail at once without a single violation having
      // changed: axe names each node by a CSS selector, the shell wraps the page in `#agnes-spa`,
      // and every recorded key moves together. "Fix the new violations" would then send the author
      // after a regression that is not there. When the per-rule counts are identical on both sides,
      // say what actually happened instead. It still fails, deliberately — an allowlist naming
      // selectors that no longer exist is a ledger nobody can shrink on purpose, and a re-record is
      // the honest way to move it. Nothing is given up by making the flip a re-record: what holds
      // the rewrite to "no new violations" is the /_legacy twin comparison below, which reads no
      // allowlist at all, never runs in RECORD mode, and compares the offending ELEMENTS and not
      // merely how often each rule fires — so a re-record cannot launder a violation in behind a
      // count that happens to balance.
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

test.describe('a11y: legacy (React page against its Jinja mirror)', () => {
  test.skip(
    legacyPairs.length === 0,
    'no spa:true route in web/spa-routes.json yet — nothing has been flipped to React',
  )
  for (const route of legacyPairs) {
    const entry = manifest.pages.find((p) => p.path === route.path)
    test(`${route.path} adds no violation over /_legacy${route.path}`, async ({ page }) => {
      // The per-page allowlist is what RECORD writes; this comparison has no baseline of its
      // own to record, and the page it audits is already covered by the recording pass.
      test.skip(RECORD, 'recording writes the per-page baseline; the twin comparison has none')
      expect(
        entry,
        `${route.path} is spa:true but not in web/gates/pages.json — run scripts/list_web_routes.py --write`,
      ).toBeDefined()
      test.skip(Boolean(entry!.skip), entry!.skip)

      // Both audits run on the same `page`: `runSeed` and `installClock` are idempotent per
      // page (render.ts caches the seeded path / installed clock), so the second navigation
      // inherits the same seeded state and the same frozen clock the first one measured.
      const path = await runSeed(page, entry!, manifest)
      const react = await auditPage(page, entry!, path)
      const legacy = await auditPage(page, entry!, `/_legacy${path}`)

      // Counted per RULE, not per (rule, node): the React page wraps its content in
      // `#agnes-spa`, so every selector legitimately differs from the Jinja mirror's and a
      // key-by-key comparison would report the wrapper as a regression on every rule. What
      // the SPA plan promises is the count — a rewrite may not introduce a violation the
      // page it replaces did not have.
      const before = countByRule(legacy)
      const regressions = Object.entries(countByRule(react))
        .filter(([id, count]) => count > (before[id] ?? 0))
        .map(
          ([id, count]) =>
            `${id}: ${count} on the React page, ${before[id] ?? 0} on the Jinja mirror`,
        )

      expect(
        regressions,
        `${route.path}: the React page has accessibility violations its /_legacy Jinja twin does not — ` +
          `fix them before the route ships; the rewrite may not regress accessibility`,
      ).toEqual([])

      // A count is not a set, and the coarse check above is only the first half. A rewrite that
      // fixes one unlabelled input and leaves another unlabelled nets to zero under that rule, and
      // the new violation ships — through this gate, and then into the allowlist, because the
      // per-page test above offers a re-record the moment the per-rule counts agree. So the nodes
      // are compared too, by `nodeSignature`: the rule plus the offending element's own markup,
      // which the `#agnes-spa` mount moves in the page without rewriting.
      //
      // A finding reported here is one of two things, and both are the author's to resolve rather
      // than the gate's to guess: a violation the Jinja page does not have, or the same violation
      // on an element the rewrite changed. This comparison keeps no allowlist — that is what makes
      // it the floor under the per-page one — so the way past it is to fix the finding.
      const mirrored = new Set(legacy.map(nodeSignature))
      const replacements = react
        .filter((v) => !mirrored.has(nodeSignature(v)))
        .map((v) => `${v.impact} ${v.id} @ ${v.target}: ${v.help}\n    ${v.html}`)

      expect(
        replacements,
        `${route.path}: the React page violates these rules on elements its /_legacy Jinja twin ` +
          'does not — the per-rule totals match, so a finding was fixed in one place and introduced ' +
          'in another. Fix them before the route ships; if instead the rewrite changed the markup ' +
          'under an existing violation, the violation still has to go.',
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
