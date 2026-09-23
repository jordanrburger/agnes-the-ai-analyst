import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { loadManifest } from './lib/manifest';
import { preparePage, settle, assertAuthenticated, runSeed } from './lib/render';
import {
  A11Y_TAGS, RECORD, RECORDED_REASON, keyOf, loadAllowlist, saveAllowlist, violationKeys,
} from './lib/allowlist';

const manifest = loadManifest();
const allowlist = loadAllowlist();
const recorded: Record<string, { id: string; target: string; reason: string }[]> = {};

test.describe.configure({ mode: RECORD ? 'serial' : 'parallel' });

test.describe('a11y: WCAG 2.1 AA per page', () => {
  for (const entry of manifest.pages) {
    test(`${entry.path}`, async ({ page }) => {
      test.skip(Boolean(entry.skip), entry.skip);
      await runSeed(page, entry);
      await preparePage(page, entry, manifest);
      await page.goto(entry.path, { waitUntil: 'load' });
      await assertAuthenticated(page, entry.path);
      await settle(page, entry);

      const results = await new AxeBuilder({ page }).withTags(A11Y_TAGS).analyze();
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

test('a11y: allowlist only names pages in the manifest', () => {
  const known = new Set(manifest.pages.map((p) => p.path));
  const orphans = Object.keys(allowlist.pages).filter((p) => !known.has(p));
  expect(orphans, 'allowlist pages with no manifest entry — remove them').toEqual([]);
});

test.afterAll(() => {
  if (!RECORD) return;
  saveAllowlist({ pages: { ...allowlist.pages, ...recorded } });
  // eslint-disable-next-line no-console
  console.log(`recorded a11y baseline for ${Object.keys(recorded).length} pages → web/gates/a11y-allowlist.json`);
});
