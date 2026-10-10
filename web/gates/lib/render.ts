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
  const target = gateUrl(requested)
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
    target.pathname,
  )
  for (const name of new Set(target.searchParams.keys())) {
    const sorted = (values: string[]) => [...values].sort()
    expect(
      sorted(url.searchParams.getAll(name)),
      `${requested} lost or changed its query parameter ${name} ${phase} — ${remedy}`,
    ).toEqual(sorted(target.searchParams.getAll(name)))
  }
}

const GATE_ORIGIN = 'http://gate.invalid'

export function gateUrl(path: string): URL {
  const url = new URL(path, GATE_ORIGIN)
  if (url.origin !== GATE_ORIGIN || !path.startsWith('/')) {
    throw new Error(`${path} is not a path on the gate server — a seed returns a path, never a URL`)
  }
  return url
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

/** The tallest viewport `capture` will grow to. Above it the page is captured the old way: that is
 *  `/documentation/api` (~120,000 px) and, until this fix, `/setup-advanced` (`skipParity` in
 *  pages.json — see below). */
const MAX_CAPTURE_VIEWPORT_HEIGHT = 16_384
/** One resize to the measured height, and two more if the page answered the new viewport by growing —
 *  a lazy image arriving, then a layout rule reacting to it. A layout that grows with the viewport
 *  forever never settles, and chasing it would only move the goalposts. */
const MAX_CAPTURE_RESIZES = 3

/** The document's height, measured the way Playwright measures it for a `fullPage` screenshot. */
async function documentHeight(page: Page): Promise<number> {
  return page.evaluate(() =>
    Math.max(
      document.body?.scrollHeight ?? 0,
      document.documentElement.scrollHeight,
      document.body?.offsetHeight ?? 0,
      document.documentElement.offsetHeight,
      document.body?.clientHeight ?? 0,
      document.documentElement.clientHeight,
    ),
  )
}

/** Wait for two rendering opportunities: the first applies whatever just changed, the second is proof
 *  it was presented. The 1 s cap is for a page that is not being rendered at all, which would
 *  otherwise never call back. */
async function presentedFrames(page: Page): Promise<void> {
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        setTimeout(resolve, 1000)
        requestAnimationFrame(() => requestAnimationFrame(() => resolve()))
      }),
  )
}

/** Wait until nothing has been requested for `quietMs`, bounded by `timeoutMs`.
 *
 *  Not `page.waitForLoadState('networkidle')`: that primitive answers for activity since the last
 *  *navigation*, and a resize is not one. Measured directly: a `loading="lazy"` image a resize just
 *  brought into view fires its request 0-50 ms later, on no schedule `requestAnimationFrame` shares —
 *  calling `networkidle` right after the resize (however many frames it has waited for first) sees
 *  nothing in flight yet and an already-idle page, and returns before the request the resize itself
 *  caused has even started. The listeners below are attached BEFORE the resize that is expected to
 *  provoke one, so a request starting on its own schedule cannot be missed the way a one-shot check
 *  can. The bound is what stops a page whose reaction never settles from wedging every capture behind
 *  it forever — `capture` moves on with whatever state exists once it fires. */
async function waitForNewRequestsToSettle(
  page: Page,
  quietMs = 500,
  timeoutMs = 5000,
): Promise<void> {
  let pending = 0
  let lastActivityAt = Date.now()
  const onRequest = () => {
    pending++
    lastActivityAt = Date.now()
  }
  const onDone = () => {
    pending = Math.max(0, pending - 1)
    lastActivityAt = Date.now()
  }
  page.on('request', onRequest)
  page.on('requestfinished', onDone)
  page.on('requestfailed', onDone)
  try {
    const startedAt = Date.now()
    for (;;) {
      const now = Date.now()
      if (pending === 0 && now - lastActivityAt >= quietMs) return
      if (now - startedAt >= timeoutMs) return
      await page.waitForTimeout(50)
    }
  } finally {
    page.off('request', onRequest)
    page.off('requestfinished', onDone)
    page.off('requestfailed', onDone)
  }
}

/** Photograph the whole page.
 *
 *  Not with `fullPage` alone. For a page taller than the viewport that asks Chromium to capture
 *  "beyond the viewport": the layout stays 800 px tall, the rest of the document is rastered when
 *  the screenshot asks for it, and the copy sometimes catches a raster whose pixel-snapped edges are
 *  one row off. The clock, the masks and the settle cannot help — nothing on the page is different —
 *  and it is not the layout either: two captures of ONE unchanged document differed. This is the
 *  capture artifact `/setup-advanced`'s `skipParity` names: one `<pre>` block's bottom edge a row
 *  taller or shorter, the same 914 pixels every time (ratio 0.00010), reproducing on CI and not
 *  locally in the same Playwright image — consistent with a raster tile boundary that only a taller
 *  viewport moves.
 *
 *  So grow the viewport to the document's height, wait for that to be presented, and take an ordinary
 *  screenshot: everything is then inside the viewport and rastered as it would be for a reader.
 *  What is photographed changes with it, uniformly — a `position: fixed` rail is as tall as the
 *  viewport, so it now spans the capture instead of its first 800 px — which a comparison of a page
 *  with itself, or with its twin, does not see. A page that is not taller than the viewport is not
 *  resized and captures exactly as before, and one taller than the ceiling is captured the old way.
 *  The viewport is put back afterwards: the next render of the same page starts from the configured one. */
export async function capture(page: Page): Promise<Buffer> {
  const original = page.viewportSize()
  try {
    if (original) {
      for (let i = 0; i < MAX_CAPTURE_RESIZES; i++) {
        const height = await documentHeight(page)
        if (height <= (page.viewportSize()?.height ?? original.height)) break
        if (height > MAX_CAPTURE_VIEWPORT_HEIGHT) break
        // Listening starts before the resize that is expected to provoke a request, not after.
        const settled = waitForNewRequestsToSettle(page)
        await page.setViewportSize({ width: original.width, height })
        // A bigger viewport is something the page reacts to: a `loading="lazy"` image below the
        // fold starts loading, an IntersectionObserver fires. `settled` is already listening for
        // that request; this is only for whatever the resize changes with no request behind it —
        // a layout rule keyed on viewport size, say — which needs a render, not a network wait.
        await presentedFrames(page)
        await settled
      }
    }
    return await page.screenshot({
      fullPage: true,
      animations: 'disabled',
      caret: 'hide',
      scale: 'css',
    })
  } finally {
    if (original) await page.setViewportSize(original)
  }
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
  if (!matchesTemplate(entry.path, gateUrl(path).pathname)) {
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
 *  Every way the bundle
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
    await mount.evaluate(
      (el) => el.childElementCount > 0 && !el.querySelector(':scope > [data-page-skeleton]'),
    ),
    `${requested}: the SPA mount #agnes-spa is still empty or still the page skeleton after ` +
      'settling — the bundle never rendered into it (a script the manifest names that the server ' +
      'does not serve, or one that threw on the way to mounting). Run `pnpm --dir web build` and ' +
      'check the browser console.',
  ).toBe(true)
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

/** Paths already given a throwaway warm-up render on this page, so a caller comparing two renders of
 *  the SAME path doesn't warm it twice, and one comparing two DIFFERENT paths (the legacy comparison)
 *  warms each once. */
const warmedPaths = new WeakMap<Page, Set<string>>()

/** One throwaway render of `path`, before the first of two renders that will be compared pixel for
 *  pixel. Its result is discarded; only its side effect on the browser matters.
 *
 *  `installReturningReader` above exists because a fresh context's first navigation differs from
 *  every later one in a way that has nothing to do with the page — there, a JS flag this shim fakes
 *  as already set. The same shape shows up one layer down, in the browser's own HTTP cache, and
 *  nothing can fake that in advance: the first fetch of a resource IS what populates it. On /home,
 *  one lazy-loaded `<img>` decoded from its first, network-fresh fetch differs by a handful of
 *  anti-aliased pixels at a rounded corner from every later decode of the same bytes served out of
 *  cache — measured directly: three renders of one page, `1↔2` and `1↔3` landed on the same 84 px
 *  (ratio 0.00001), `2↔3` on zero. Nothing about the PAGE differs between the compared pair; only
 *  which fetch is the first one does. A real reader's first visit is exactly render 1's state, so it
 *  is not the one to make deterministic — every render the gates compare is made to start from
 *  render 2's state instead, the same way `installReturningReader` starts every capture past the
 *  tour a genuine first-time reader would still see. */
export async function warmUp(
  page: Page,
  path: string,
  entry: PageEntry,
  manifest: Manifest,
): Promise<void> {
  let done = warmedPaths.get(page)
  if (!done) {
    done = new Set()
    warmedPaths.set(page, done)
  }
  if (done.has(path)) return
  done.add(path)
  await renderOnce(page, path, entry, manifest)
}
