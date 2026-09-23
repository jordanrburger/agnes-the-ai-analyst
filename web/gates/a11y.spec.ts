import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { loadManifest } from './lib/manifest';
import { installClock, settle, gotoPage, runSeed } from './lib/render';
import {
  A11Y_TAGS, RECORD, RECORDED_REASON, keyOf, loadAllowlist, saveAllowlist, violationKeys,
} from './lib/allowlist';
import type { AllowEntry } from './lib/allowlist';

const manifest = loadManifest();
const allowlist = loadAllowlist();
const recorded: Record<string, { id: string; target: string; reason: string }[]> = {};

test.describe.configure({ mode: RECORD ? 'serial' : 'parallel' });

test.describe('a11y: WCAG 2.1 AA per page', () => {
  for (const entry of manifest.pages) {
    test(`${entry.path}`, async ({ page }) => {
      // Record an EMPTY finding set for a skipped page so a page that later gains a `skip`
      // has its stale entries dropped: the per-page stale check below never runs on a skipped
      // test, so without this they would survive every re-record unnoticed.
      if (RECORD && entry.skip) recorded[entry.path] = [];
      test.skip(Boolean(entry.skip), entry.skip);
      await runSeed(page, entry, manifest);
      // Clock only — never `preparePage`: its masks set `visibility:hidden`, which removes the masked
      // regions from the accessibility tree and would silently exclude them from the axe audit.
      await installClock(page, entry, manifest);
      await gotoPage(page, entry.path);
      await settle(page, entry);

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
      const results = await new AxeBuilder({ page })
        .withTags(A11Y_TAGS)
        .setLegacyMode(true)
        .analyze();
      const found = violationKeys(results);
      const allowed = allowlist.pages[entry.path] ?? [];

      if (RECORD) {
        recorded[entry.path] = found.map((v) => ({
          id: v.id,
          target: v.target,
          reason: allowed.find((a) => keyOf(a) === keyOf(v))?.reason ?? RECORDED_REASON,
        }));
        return;
      }

      const allowedKeys = new Set(allowed.map(keyOf));
      const foundKeys = new Set(found.map(keyOf));
      const unexpected = found.filter((v) => !allowedKeys.has(keyOf(v)));
      const stale = allowed.filter((a) => !foundKeys.has(keyOf(a)));

      expect(unexpected.map((v) => `${v.impact} ${v.id} @ ${v.target}: ${v.help}`),
        `${entry.path}: new accessibility violations — fix them; the allowlist only shrinks`).toEqual([]);
      expect(stale.map(keyOf),
        `${entry.path}: allowlist entries that no longer fire — remove them from web/gates/a11y-allowlist.json`).toEqual([]);
    });
  }
});

test('a11y: allowlist only names pages this gate audits', () => {
  // Not under RECORD: this test reads the allowlist as it stands on disk, but the
  // recording pass has not written yet (afterAll does), so it would report exactly
  // the orphans that pass is about to drop — a red gate for work already done.
  test.skip(RECORD, 'the recording pass drops orphaned entries; nothing to report');
  // Skipped pages count as unknown: their per-page test never runs, so the stale check
  // above cannot reach their entries and only this test can report them.
  const audited = new Set(manifest.pages.filter((p) => !p.skip).map((p) => p.path));
  const orphans = Object.keys(allowlist.pages).filter((p) => !audited.has(p));
  expect(orphans,
    'allowlist pages this gate no longer audits (gone from pages.json, or now skipped) — remove them').toEqual([]);
});

test.afterAll(() => {
  if (!RECORD) return;
  // Reconcile against the manifest rather than merging over the old allowlist: a page REMOVED
  // from pages.json never gets a `recorded` key, so spreading the old pages first carried its
  // findings through every re-record and only a hand edit could ever clear them — while the
  // orphan test above, which is the thing that reports them, is skipped during recording.
  // A page still in the manifest whose test did not run (a `--grep`-filtered pass, an
  // interrupted one) keeps what it had: that baseline was measured, just not re-measured now.
  const pages: Record<string, AllowEntry[]> = {};
  for (const entry of manifest.pages) {
    const entries = recorded[entry.path] ?? allowlist.pages[entry.path];
    if (entries) pages[entry.path] = entries;
  }
  saveAllowlist({ pages });
  // eslint-disable-next-line no-console
  console.log(`recorded a11y baseline for ${Object.keys(recorded).length} pages → web/gates/a11y-allowlist.json`);
});
