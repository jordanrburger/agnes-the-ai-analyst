import type { Page } from '@playwright/test'
import { expect } from '@playwright/test'
import { GATE_CLOCK } from '../../playwright.config'
import { matchesTemplate } from '../../src/routePattern'
import type { Manifest, PageEntry } from './manifest'

const DEFAULT_SETTLE_MS = 300

/** Pages already carrying the fixed clock. Playwright installs a clock into a page ONCE — a second
 *  `page.clock.install` on the same page throws — and both `selftest` and `legacy` render twice on
 *  one page, so `installClock` must be a no-op the second time. */
const clocked = new WeakSet<Page>()
/** Pages already carrying the mask stylesheet hook — tracked apart from the clock so the a11y gate
 *  can take the clock without the masks. */
const masked = new WeakSet<Page>()
/** Pages whose seed has already run, mapped to the concrete path the seed produced (or, for an
 *  unparameterized page, `entry.path` itself). Unlike the clock, a seed is not idempotent in
 *  general — a POST that inserts a row inserts it again — and both legacy comparisons audit two
 *  paths on ONE page. Seeding a second time would leave the twins looking at different data, and
 *  the comparison would then be about the seed rather than about the rewrite. */
const seededPath = new WeakMap<Page, string>()

/** Install the fixed clock before the FIRST navigation on a page; a no-op on every later call. */
export async function installClock(
  page: Page,
  _entry: PageEntry,
  _manifest: Manifest,
): Promise<void> {
  if (clocked.has(page)) return
  clocked.add(page)
  await page.clock.install({ time: GATE_CLOCK })
}

/** Pages already told the onboarding tours have been seen — once per page, before any navigation. */
const returning = new WeakSet<Page>()

/** Render every page as a reader who has been here before.
 *
 *  The onboarding coach-marks auto-launch once per browser profile, gated on
 *  `localStorage['agnes.tour.<id>.seen']` (app/web/static/js/tour.js). A gate context is brand new
 *  on every run, so the FIRST render of a page gets the popover and the second — same context, flag
 *  now written — does not: the selftest reported /agents as a page that does not render
 *  deterministically, and which of the two renders the a11y audit saw depended on what else had run
 *  first. Neither is a finding about the page.
 *
 *  The shim answers for the seen flags and delegates everything else, rather than writing flags for
 *  a fixed list of tour ids: the ids live in tour.js's `TOURS`, and a list duplicated here would go
 *  stale silently — the new tour's popover would just start appearing in captures again. */
export async function installReturningReader(page: Page): Promise<void> {
  if (returning.has(page)) return
  returning.add(page)
  await page.addInitScript(() => {
    const real = Storage.prototype.getItem
    Storage.prototype.getItem = function (key: string): string | null {
      return /^agnes\.tour\..+\.seen$/.test(key) ? '1' : real.call(this, key)
    }
  })
}

/** Hide the masked regions (global + per-page selectors) on every navigation of this page.
 *  PARITY ONLY: `visibility:hidden` removes a region from the accessibility tree, so masking before
 *  axe would silently drop it from the audit — the a11y gate calls `installClock`, never this. */
export async function applyMasks(page: Page, entry: PageEntry, manifest: Manifest): Promise<void> {
  if (masked.has(page)) return
  masked.add(page)
  const masks = [...manifest.globalMasks, ...entry.masks]
  if (masks.length > 0) {
    // visibility (not display) keeps the layout the masked element occupies.
    //
    // `font-size:0` is the other half of that, and hiding the pixels alone is not enough
    // without it: an auto-width element is sized BY its live text, so a masked region whose
    // text ticks still reflows everything around it. The footer's build slot is the case that
    // proved it — `dev · updated <n>s ago` loses a fraction of a pixel of width each second,
    // which re-centres the whole footer line and shifted every glyph in it sub-pixel on 58 of
    // the 89 pages. Perceptual compare swallowed that; `'exact'`, which the selftest uses,
    // counts it. Collapsing the text keeps the box the element DECLARES (padding, borders, an
    // explicit width, the separator margins) and drops only the part the live content
    // contributed — which is the part a mask has already declared non-deterministic.
    await page.addInitScript((selectors: string) => {
      document.addEventListener('DOMContentLoaded', () => {
        const style = document.createElement('style')
        style.setAttribute('data-gate-mask', '')
        style.textContent = `${selectors}{visibility:hidden !important;font-size:0 !important}`
        document.head.appendChild(style)
      })
    }, masks.join(','))
  }
}

/** The parity gate's preparation: clock + masks, both idempotent per page (both renders of a
 *  comparison share one page, and they share one `entry`, so the masks are the same too). */
export async function preparePage(page: Page, entry: PageEntry, manifest: Manifest): Promise<void> {
  await installClock(page, entry, manifest)
  await installReturningReader(page)
  await applyMasks(page, entry, manifest)
}

/** Fail loudly when the page under test is not the page that was requested. Playwright follows
 *  redirects silently, so without this a `/login` redirect (dev-mode auth did not take) would make
 *  every page "match" the login form, and a `/` redirect (a feature switch off, a Postgres-only page
 *  on the DuckDB dev server) would audit the HOME page under the gated route's name. A page that
 *  legitimately cannot render here carries a `skip` with a reason; nothing is audited by proxy. */
export type LandingPhase = 'on load' | 'after settling'

export async function assertLanded(
  page: Page,
  requested: string,
  phase: LandingPhase = 'on load',
): Promise<void> {
  const url = new URL(page.url())
  expect(
    url.pathname,
    `${requested} redirected to the login page ${phase} — is LOCAL_DEV_MODE=1 set on the server?`,
  ).not.toBe('/login')
  const remedy =
    phase === 'on load'
      ? 'enable its feature switch in web/gates/serve.sh or give it a "skip" with a reason in pages.json'
      : 'a script on the page redirected after the page had already landed, so the capture and the axe audit ' +
        'would both be of that page under this route\'s name — fix the route, or give it a "skip" with a reason in pages.json'
  expect(url.pathname, `${requested} redirected to ${url.pathname} ${phase} — ${remedy}`).toBe(
    requested,
  )
}

/** Wait for the page's own fetches to finish, fonts, an optional page-specific selector, then a
 *  short settle for the DOM those fetches populate.
 *
 *  `networkidle` is what makes a fetch-populated page capture the same twice. A fixed delay alone
 *  raced every page that renders its body from an API call after `load`: on a loaded CI runner
 *  /admin/server-config's `GET /api/admin/server-config` sometimes answered after the settle, so one
 *  capture had the ~40 rendered sections and the other only the static shell (40,995 vs 4,147 px
 *  tall), and /admin/telemetry, /admin/users and the a11y audit of /admin/server-config flaked the
 *  same way. Chained fetches (one issued from another's handler) keep the network busy without a
 *  gap, so the whole chain is covered; the settle delay below then covers the synchronous render
 *  that follows the last response. A request a page issues only after a TIMER (a gap of more than
 *  networkidle's 500 ms) is not covered: such a page declares its own readiness through `waitFor`
 *  in pages.json, as /admin/sync does (a 503 on its registry read defers the fill to the next 5 s
 *  status tick). */
export async function settle(page: Page, entry: PageEntry): Promise<void> {
  await page.waitForLoadState('load')
  await page.waitForLoadState('networkidle')
  await page.evaluate(() => (document as Document & { fonts: FontFaceSet }).fonts.ready)
  if (entry.waitFor) await page.locator(entry.waitFor).first().waitFor({ state: 'visible' })
  await page.waitForTimeout(entry.settleMs ?? DEFAULT_SETTLE_MS)
}

export async function capture(page: Page): Promise<Buffer> {
  return page.screenshot({ fullPage: true, animations: 'disabled', caret: 'hide', scale: 'css' })
}

/** Run the page's optional seed module (web/gates/seed/<name>.ts) once, before the first capture,
 *  and return the concrete path the comparison should render.
 *
 *  The fixed clock is installed FIRST (idempotent, so renderOnce's later `preparePage` only adds the
 *  masks — the a11y gate, which never masks, installs the same clock and nothing more), which gives
 *  `seed(page)` a fixed, deterministic contract: it runs in the dev-mode session under the gate
 *  clock. Seed through `page.request` (API calls share the browser context's cookies) or `page.goto`
 *  (UI-driven seeding) — either way the later renderOnce sees the data.
 *
 *  A page with no seed answers with its own `entry.path` — unless that path is itself a template,
 *  which no seed can mean anything but a bug: a template has no concrete path of its own, so with no
 *  seed there is nothing to render. A seed's returned path must still match the template it was
 *  named for, or the comparison would silently audit some other route under this one's name. */
export async function runSeed(page: Page, entry: PageEntry, manifest: Manifest): Promise<string> {
  const known = seededPath.get(page)
  if (known !== undefined) return known
  if (!entry.seed) {
    if (entry.path.includes('{')) {
      throw new Error(
        `${entry.path} is a template and has no seed — see docs/frontend-gates.md → Parameterized routes`,
      )
    }
    return entry.path
  }
  await installClock(page, entry, manifest)
  const mod = (await import(`../seed/${entry.seed}.ts`)) as {
    seed: (page: Page) => Promise<void | { path: string }>
  }
  const out = await mod.seed(page)
  const path = out?.path ?? entry.path
  if (!matchesTemplate(entry.path, path)) {
    throw new Error(`seed ${entry.seed} returned ${path}, which does not match ${entry.path}`)
  }
  seededPath.set(page, path)
  return path
}

/** Navigate to `path` and prove the page under test is the real one: a response arrived, it is the
 *  requested path (not a silently-followed redirect), and it is not an error document. The status
 *  check is not redundant with `assertLanded`: an error page KEEPS the requested pathname, so a
 *  route that starts answering a rendered 500 lands on itself and would otherwise be screenshotted
 *  and axe-audited as if it were the page — a green gate over a broken route. Both gates go through
 *  here so neither can drift into checking less than the other. */
export async function gotoPage(page: Page, path: string): Promise<void> {
  const response = await page.goto(path, { waitUntil: 'load' })
  expect(response, `${path}: no response`).not.toBeNull()
  await assertLanded(page, path)
  expect(
    response!.status(),
    `${path}: server answered ${response!.status()} — the gate would otherwise check the error page under this route's name`,
  ).toBeLessThan(400)
  await assertNotANotice(page, path)
}

/** Fail loudly when the page is a notice standing in for the application. Two produce one: with no
 *  built bundle the shell substitutes its own (app/web/spa.py::asset_tags), and a path the server
 *  lists as a SPA route that the bundle has no screen for gets the router's handoff notice
 *  (web/src/routes/__root.tsx). Both answer 200 on the requested path, so neither the status check
 *  nor `assertLanded` sees anything wrong, and either would be screenshotted and axe-audited under
 *  the React route's name — a green gate over a page the reader never gets. A Jinja page carries no
 *  such element, so this costs it nothing. The notice's own text goes into the failure so it says
 *  which one fired. */
export async function assertNotANotice(
  page: Page,
  requested: string,
  phase: LandingPhase = 'on load',
): Promise<void> {
  expect(
    await page.locator('.spa-missing').allInnerTexts(),
    `${requested}: rendered a notice in place of the application ${phase} — if it names the bundle, ` +
      'run `pnpm --dir web build` (or set AGNES_SPA_DEV_SERVER for the Vite dev server) before the gates',
  ).toEqual([])
}

/** Fail when a React route's mount is still empty once the page has settled.
 *
 *  The shell renders `<div id="agnes-spa"></div>` and the bundle fills it. Every way the bundle
 *  can fail to run — a manifest entry pointing at a script that 404s, a module that throws before
 *  it mounts — leaves that div exactly as the server sent it, and nothing else about the page
 *  looks wrong: the status is 200, the path is the requested one, and neither notice element is
 *  present (the shell's own needs a MISSING manifest, the router's needs the router to be
 *  running). An empty shell screenshots identically twice and gives axe nothing to find, so both
 *  gates would go green over a route that renders no page at all — the exact failure
 *  `assertNotANotice` exists to catch, by the one route it cannot see. A Jinja page has no mount
 *  and is not asked for one. */
export async function assertSpaMounted(page: Page, requested: string): Promise<void> {
  const mount = page.locator('#agnes-spa')
  if ((await mount.count()) === 0) return
  expect(
    await mount.evaluate((el) => el.childElementCount),
    `${requested}: the SPA mount #agnes-spa is still empty after settling — the bundle never ` +
      'rendered into it (a script the manifest names that the server does not serve, or one that ' +
      'threw on the way to mounting). Run `pnpm --dir web build` and check the browser console.',
  ).toBeGreaterThan(0)
}

/** Navigate, settle, and prove the landing a SECOND time — the entry point both gates use.
 *
 *  `gotoPage` checks the path the instant the document loads. `settle` then waits for fonts, an
 *  optional selector and a fixed delay, and every measurement happens after that wait, not before
 *  it. A client-side `location.replace` — the shape `/skills` already has, bouncing to `/library`
 *  unless it is entered as a deep link — fires inside that window, and a path that was right only
 *  before the wait is evidence about nothing: the screenshot and the axe audit would both be of the
 *  destination, filed under this route's name. That is the same green-gate-over-the-wrong-document
 *  failure `gotoPage` exists to prevent, one step later, so the check is repeated where the
 *  measurement actually happens. Both gates come through here for the same reason they share
 *  `gotoPage`: neither can drift into measuring a page the other would have refused. */
export async function gotoSettled(page: Page, path: string, entry: PageEntry): Promise<void> {
  await gotoPage(page, path)
  await settle(page, entry)
  await assertLanded(page, path, 'after settling')
  // Repeated here for the same reason as the landing check, and it is the check that MATTERS for a
  // React route: the shell's own notice is in the HTML `gotoPage` sees, but the router's mounts
  // asynchronously and typically renders AFTER the load event — so on load there is nothing to find
  // yet. Every measurement happens after `settle`, which is where a notice has to be absent.
  await assertNotANotice(page, path, 'after settling')
  await assertSpaMounted(page, path)
}

export async function renderOnce(
  page: Page,
  path: string,
  entry: PageEntry,
  manifest: Manifest,
): Promise<Buffer> {
  await preparePage(page, entry, manifest)
  await gotoSettled(page, path, entry)
  return capture(page)
}
