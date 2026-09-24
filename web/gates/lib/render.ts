import type { Page } from '@playwright/test';
import { expect } from '@playwright/test';
import { GATE_CLOCK } from '../../playwright.config';
import type { Manifest, PageEntry } from './manifest';

const DEFAULT_SETTLE_MS = 300;

/** Pages already carrying the fixed clock. Playwright installs a clock into a page ONCE — a second
 *  `page.clock.install` on the same page throws — and both `selftest` and `legacy` render twice on
 *  one page, so `installClock` must be a no-op the second time. */
const clocked = new WeakSet<Page>();
/** Pages already carrying the mask stylesheet hook — tracked apart from the clock so the a11y gate
 *  can take the clock without the masks. */
const masked = new WeakSet<Page>();
/** Pages whose seed has already run. Unlike the clock, a seed is not idempotent in general — a
 *  POST that inserts a row inserts it again — and both legacy comparisons audit two paths on ONE
 *  page. Seeding a second time would leave the twins looking at different data, and the comparison
 *  would then be about the seed rather than about the rewrite. */
const seeded = new WeakSet<Page>();

/** Install the fixed clock before the FIRST navigation on a page; a no-op on every later call. */
export async function installClock(page: Page, _entry: PageEntry, _manifest: Manifest): Promise<void> {
  if (clocked.has(page)) return;
  clocked.add(page);
  await page.clock.install({ time: GATE_CLOCK });
}

/** Hide the masked regions (global + per-page selectors) on every navigation of this page.
 *  PARITY ONLY: `visibility:hidden` removes a region from the accessibility tree, so masking before
 *  axe would silently drop it from the audit — the a11y gate calls `installClock`, never this. */
export async function applyMasks(page: Page, entry: PageEntry, manifest: Manifest): Promise<void> {
  if (masked.has(page)) return;
  masked.add(page);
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

/** The parity gate's preparation: clock + masks, both idempotent per page (both renders of a
 *  comparison share one page, and they share one `entry`, so the masks are the same too). */
export async function preparePage(page: Page, entry: PageEntry, manifest: Manifest): Promise<void> {
  await installClock(page, entry, manifest);
  await applyMasks(page, entry, manifest);
}

/** Fail loudly when the page under test is not the page that was requested. Playwright follows
 *  redirects silently, so without this a `/login` redirect (dev-mode auth did not take) would make
 *  every page "match" the login form, and a `/` redirect (a feature switch off, a Postgres-only page
 *  on the DuckDB dev server) would audit the HOME page under the gated route's name. A page that
 *  legitimately cannot render here carries a `skip` with a reason; nothing is audited by proxy. */
export async function assertLanded(page: Page, requested: string): Promise<void> {
  const url = new URL(page.url());
  expect(url.pathname, `${requested} redirected to the login page — is LOCAL_DEV_MODE=1 set on the server?`)
    .not.toBe('/login');
  expect(
    url.pathname,
    `${requested} redirected to ${url.pathname} — enable its feature switch in web/gates/serve.sh or give it a "skip" with a reason in pages.json`,
  ).toBe(requested);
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

/** Run the page's optional seed module (web/gates/seed/<name>.ts) once, before the first capture.
 *  The fixed clock is installed FIRST (idempotent, so renderOnce's later `preparePage` only adds the
 *  masks — the a11y gate, which never masks, installs the same clock and nothing more), which gives
 *  `seed(page)` a fixed, deterministic contract: it runs in the dev-mode session under the gate
 *  clock. Seed through `page.request` (API calls share the browser context's cookies) or `page.goto`
 *  (UI-driven seeding) — either way the later renderOnce sees the data. */
export async function runSeed(page: Page, entry: PageEntry, manifest: Manifest): Promise<void> {
  if (!entry.seed || seeded.has(page)) return;
  seeded.add(page);
  await installClock(page, entry, manifest);
  const mod = (await import(`../seed/${entry.seed}.ts`)) as { seed: (page: Page) => Promise<void> };
  await mod.seed(page);
}

/** Navigate to `path` and prove the page under test is the real one: a response arrived, it is the
 *  requested path (not a silently-followed redirect), and it is not an error document. The status
 *  check is not redundant with `assertLanded`: an error page KEEPS the requested pathname, so a
 *  route that starts answering a rendered 500 lands on itself and would otherwise be screenshotted
 *  and axe-audited as if it were the page — a green gate over a broken route. Both gates go through
 *  here so neither can drift into checking less than the other. */
export async function gotoPage(page: Page, path: string): Promise<void> {
  const response = await page.goto(path, { waitUntil: 'load' });
  expect(response, `${path}: no response`).not.toBeNull();
  await assertLanded(page, path);
  expect(response!.status(), `${path}: server answered ${response!.status()} — the gate would otherwise check the error page under this route's name`).toBeLessThan(400);
}

export async function renderOnce(page: Page, path: string, entry: PageEntry, manifest: Manifest): Promise<Buffer> {
  await preparePage(page, entry, manifest);
  await gotoPage(page, path);
  await settle(page, entry);
  return capture(page);
}
