import type { Page } from '@playwright/test';
import { expect } from '@playwright/test';
import { GATE_CLOCK } from '../../playwright.config';
import type { Manifest, PageEntry } from './manifest';

const DEFAULT_SETTLE_MS = 300;

/** Install the fixed clock and the mask stylesheet hook before navigation. */
export async function preparePage(page: Page, entry: PageEntry, manifest: Manifest): Promise<void> {
  await page.clock.install({ time: GATE_CLOCK });
  const masks = [...manifest.globalMasks, ...entry.masks];
  if (masks.length > 0) {
    // visibility (not display) keeps the layout the masked element occupies.
    await page.addInitScript((selectors: string) => {
      document.addEventListener('DOMContentLoaded', () => {
        const style = document.createElement('style');
        style.setAttribute('data-gate-mask', '');
        style.textContent = `${selectors}{visibility:hidden !important}`;
        document.head.appendChild(style);
      });
    }, masks.join(','));
  }
}

/** Fail loudly when dev-mode auth did not take: every page would otherwise "match" the login form. */
export async function assertAuthenticated(page: Page, requested: string): Promise<void> {
  const url = new URL(page.url());
  expect(url.pathname, `${requested} redirected to the login page — is LOCAL_DEV_MODE=1 set on the server?`)
    .not.toBe('/login');
}

/** Wait for fonts, an optional page-specific selector, then a short settle for fetch-populated tables. */
export async function settle(page: Page, entry: PageEntry): Promise<void> {
  await page.waitForLoadState('load');
  await page.evaluate(() => (document as Document & { fonts: FontFaceSet }).fonts.ready);
  if (entry.waitFor) await page.locator(entry.waitFor).first().waitFor({ state: 'visible' });
  await page.waitForTimeout(entry.settleMs ?? DEFAULT_SETTLE_MS);
}

export async function capture(page: Page): Promise<Buffer> {
  return page.screenshot({ fullPage: true, animations: 'disabled', caret: 'hide', scale: 'css' });
}

/** Run the page's optional seed module (web/gates/seed/<name>.ts) once, before the first capture. */
export async function runSeed(page: Page, entry: PageEntry): Promise<void> {
  if (!entry.seed) return;
  const mod = (await import(`../seed/${entry.seed}.ts`)) as { seed: (page: Page) => Promise<void> };
  await mod.seed(page);
}

export async function renderOnce(page: Page, path: string, entry: PageEntry, manifest: Manifest): Promise<Buffer> {
  await preparePage(page, entry, manifest);
  const response = await page.goto(path, { waitUntil: 'load' });
  expect(response, `${path}: no response`).not.toBeNull();
  await assertAuthenticated(page, path);
  expect(response!.status(), `${path}: unexpected status`).toBeLessThan(400);
  await settle(page, entry);
  return capture(page);
}
