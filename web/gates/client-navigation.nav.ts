import { expect, test as base, type Page } from '@playwright/test'
import { ensureAgent } from './seed/agent-builder'
import { ensureArtifact } from './seed/artifact'
import { ensurePackage } from './seed/data-package'
import { seed as ensureTable } from './seed/table'
import {
  clientNavigate,
  ensureUser,
  markDocument,
  openPage,
  sameDocument,
  setClientNavigation,
  viewAs,
} from './lib/navigation'

const PRIVATE_PACKAGE = 'nav-smoke-private'
const MEMBER = 'nav-smoke-member@example.com'
const DEV_USER = 'dev@localhost'
const REFUSED = /don’t have access|Not shared with you/
const NOT_FOUND = /^This page doesn’t exist$/
const NOT_FOUND_TITLE = /^Error 404 — /

const OFF_401 =
  'With the switch off every section crossing is a document load the server authenticates, and the gate server (LOCAL_DEV_MODE) signs every request in; the server redirect is covered by tests/test_spa_shell.py.'

type Skippable = string | { skip: string }

interface Archetype {
  name: string
  path: string
  lands?: string
  serverResolved?: string
  shows: string
  from: string
  reach: (page: Page) => Promise<void>
  away: { href: string; path: string }
  forbidden: Skippable
  unknownId: Skippable
  idFrom?: string
  unknownPath: string
}

const viaAccount = (href: string) => async (page: Page) => {
  const account = page.getByRole('button', { name: /^Account — / }).first()
  const link = page.locator(`#userMenuPanel a[href="${href}"]:visible`).first()
  const from = page.url()
  await expect(async () => {
    if (page.url() !== from) return
    if ((await account.getAttribute('aria-expanded')) !== 'true') await account.click()
    await link.click({ timeout: 1_000 })
  }).toPass()
}

const click = (href: string) =>
  href === '/admin'
    ? viaAccount(href)
    : (page: Page) => page.locator(`a[href="${href}"]:visible`).first().click()

const ARCHETYPES: Archetype[] = [
  {
    name: 'list page',
    path: '/artifacts',
    shows: 'Gate artifact',
    from: '/library',
    reach: click('/artifacts'),
    away: { href: '/admin', path: '/admin' },
    forbidden: '/metric-catalog/requests',
    unknownId: { skip: 'A list page has no id; its records open on the detail archetype.' },
    unknownPath: '/artifacts-nav-smoke-missing',
  },
  {
    name: 'detail page with id',
    path: '/catalog/p/gates-detail-package',
    shows: 'Gates detail package',
    from: '/artifacts',
    reach: async (page) => {
      await click('/data-packages')(page)
      await visible(page, 'Gates detail package').click()
      await click('/catalog/p/gates-detail-package')(page)
    },
    away: { href: '/admin', path: '/admin' },
    forbidden: `/catalog/p/${PRIVATE_PACKAGE}`,
    unknownId: '/catalog/p/nav-smoke-missing',
    idFrom: '/catalog/p/gates-detail-package',
    unknownPath: '/catalog/nav-smoke-missing',
  },
  {
    name: 'admin page',
    path: '/admin/users',
    shows: DEV_USER,
    from: '/artifacts',
    reach: async (page) => {
      await click('/admin')(page)
      await click('/admin/users')(page)
    },
    away: { href: '/artifacts', path: '/artifacts' },
    forbidden: '/admin/users',
    unknownId: '/admin/users/nav-smoke-missing',
    unknownPath: '/admin/nav-smoke-missing',
  },
  {
    name: 'settings or sub-section page',
    path: '/settings/profile',
    shows: DEV_USER,
    from: '/artifacts',
    reach: viaAccount('/settings/profile'),
    away: { href: '/admin', path: '/admin' },
    forbidden: '/wallet',
    unknownId: '/wallet/purchases/nav-smoke-missing',
    unknownPath: '/settings/nav-smoke-missing',
  },
  {
    name: 'query-param deep link',
    path: '/library?section=data_package',
    lands: '/data-packages',
    serverResolved:
      'The client hands a query the Library redirect acts on to the server (clientRedirect in web/src/routeGate.ts), so entering it is a document load in both modes.',
    shows: 'Gates detail package',
    from: '/artifacts',
    reach: (page) => clientNavigate(page, '/library?section=data_package'),
    away: { href: '/admin', path: '/admin' },
    forbidden: {
      skip: 'Readable by every signed-in user; the redirect it takes is the same for every role.',
    },
    unknownId: '/library/nav-smoke-missing',
    unknownPath: '/library-nav-smoke-missing',
  },
  {
    name: 'full-screen app (chat, agents)',
    path: '/agents',
    shows: 'Gates builder agent',
    from: '/library',
    reach: click('/agents'),
    away: { href: '/admin', path: '/admin' },
    forbidden: {
      skip: 'Gated by a feature switch for everyone, not by role; a switched-off guard sends home.',
    },
    unknownId: '/agents/schedule-proposals/nav-smoke-missing',
    unknownPath: '/agents-nav-smoke-missing',
  },
]

const landing = (a: Archetype) => a.lands ?? a.path

const visible = (page: Page, text: string) => page.getByText(text).filter({ visible: true }).first()

const test = base.extend<{ crashes: string[] }>({
  crashes: [
    async ({ page }, use) => {
      const crashes: string[] = []
      page.on('pageerror', (error) => crashes.push(error.message))
      await use(crashes)
      expect(crashes, 'uncaught page errors').toEqual([])
    },
    { auto: true },
  ],
})

let member: string

test.beforeAll(async ({ browser }) => {
  const page = await browser.newPage()
  await ensureArtifact(page)
  await ensurePackage(page)
  await ensurePrivatePackage(page)
  await ensureAgent(page)
  member = await ensureUser(page, MEMBER)
  await page.close()
})

test.afterAll(async ({ browser }) => {
  const page = await browser.newPage()
  await setClientNavigation(page, false)
  await page.close()
})

for (const on of [true, false]) {
  test.describe(`client navigation ${on ? 'on' : 'off'}`, () => {
    test.beforeAll(async ({ browser }) => {
      const page = await browser.newPage()
      await setClientNavigation(page, on)
      await page.close()
    })

    for (const archetype of ARCHETYPES) {
      test.describe(archetype.name, () => {
        test('deep link renders the page with its data', async ({ page }) => {
          await page.goto(archetype.path)
          await expect(page).toHaveURL(pathOf(landing(archetype)))
          await expect(visible(page, archetype.shows)).toBeVisible()
        })

        test('section crossing and back/forward', async ({ page }) => {
          await openPage(page, archetype.from)
          await archetype.reach(page)
          await expect(page).toHaveURL(pathOf(landing(archetype)))
          await expect(visible(page, archetype.shows)).toBeVisible()
          expect(
            await sameDocument(page),
            archetype.serverResolved ?? 'crossing into the page reloaded the document',
          ).toBe(on && !archetype.serverResolved)

          await markDocument(page)
          await click(archetype.away.href)(page)
          await expect(page).toHaveURL(pathOf(archetype.away.path))
          await expect(page.locator('#agnes-spa h1').first()).toBeVisible()
          expect(await sameDocument(page), 'crossing out of the page reloaded the document').toBe(
            on,
          )

          await page.goBack()
          await expect(page).toHaveURL(pathOf(landing(archetype)))
          await expect(visible(page, archetype.shows)).toBeVisible()
          if (on) expect(await sameDocument(page), 'back reloaded the document').toBe(true)

          await page.goForward()
          await expect(page).toHaveURL(pathOf(archetype.away.path))
          await expect(page.locator('#agnes-spa h1').first()).toBeVisible()
          if (on) expect(await sameDocument(page), 'forward reloaded the document').toBe(true)
        })

        test('401 goes to login and returns to the page', async ({ page }) => {
          test.skip(!on, OFF_401)
          await openPage(page, archetype.from)
          let expired = true
          let next: string | null = null
          page.on('request', (request) => {
            const url = new URL(request.url())
            if (request.isNavigationRequest() && url.pathname === '/login') {
              next = url.searchParams.get('next')
              expired = false
            }
          })
          await page.route('**/api/**', (route) => {
            const frame = route.request().frame()
            const url = new URL(frame.url())
            const atTarget = [archetype.path, landing(archetype)].includes(
              `${url.pathname}${url.search}`,
            )
            return expired && frame === page.mainFrame() && atTarget
              ? route.fulfill({
                  status: 401,
                  contentType: 'application/json',
                  body: JSON.stringify({ detail: 'Not authenticated' }),
                })
              : route.fallback()
          })
          await clientNavigate(page, archetype.path)
          await expect
            .poll(() => next !== null && [archetype.path, landing(archetype)].includes(next), {
              message: 'login did not preserve the requested page or its canonical target',
            })
            .toBe(true)
          await expect(page).toHaveURL(pathOf(landing(archetype)))
          await expect(visible(page, archetype.shows)).toBeVisible()
        })

        test('403 shows the refusal a document load shows', async ({ page }) => {
          const target = archetype.forbidden
          test.skip(typeof target !== 'string', skipReason(target))
          await viewAs(page, member)
          await expectServedRefusal(page, target as string, on)
        })

        test('404 for an unknown id', async ({ page }) => {
          const target = archetype.unknownId
          test.skip(typeof target !== 'string', skipReason(target))
          await openPage(page, (on && archetype.idFrom) || '/home')
          const title = await page.title()
          await clientNavigate(page, target as string)
          await expect(page.getByRole('heading', { name: NOT_FOUND }).first()).toBeVisible()
          await expect(page).toHaveTitle(NOT_FOUND_TITLE)
          expect(await sameDocument(page), 'the not-found state reloaded the document').toBe(on)
          await page.goBack()
          await expect(page).toHaveTitle(title)
        })

        test('404 for an unknown path', async ({ page }) => {
          await openPage(page, '/home')
          await clientNavigate(page, archetype.unknownPath)
          await expect(page).toHaveURL(pathOf(archetype.unknownPath))
          await expect(page.getByRole('heading', { name: NOT_FOUND }).first()).toBeVisible()
          await expect(page).toHaveTitle(NOT_FOUND_TITLE)
        })
      })
    }

    test.describe('explained refusal', () => {
      test('the data-package bridge from an admin URL', async ({ page }) => {
        const { id } = await ensurePackage(page)
        await viewAs(page, member)
        await expectServedRefusal(page, `/admin/data-packages/${id}`, on)
        await expect(
          statePage(page).getByRole('link', { name: /Open Gates detail package/ }),
        ).toBeVisible()
      })

      test('admin mode paused', async ({ page }) => {
        await openPage(page, '/home')
        const paused = await page.request.post('/api/me/elevation', { data: { paused: true } })
        expect(paused.ok(), `pause admin mode: ${paused.status()}`).toBe(true)
        await expectServedRefusal(page, '/admin/users', on)
        await expect(statePage(page)).toContainText('You paused admin mode')
      })
    })

    test.describe('plain in-app links in shared patterns', () => {
      const LINKS = [
        {
          from: '/catalog/p/gates-detail-package',
          link: 'a.page-header__back',
          lands: '/data-packages',
        },
        {
          from: '/admin/users',
          link: 'a.tab-strip__item[href="/admin/tokens"]',
          lands: '/admin/tokens',
        },
        {
          from: '/metric-catalog',
          link: 'a[href="/metric-catalog/requests"]',
          lands: '/metric-catalog/requests',
        },
      ]
      for (const { from, link, lands } of LINKS) {
        test(`${link} on ${from}`, async ({ page }) => {
          await openPage(page, from)
          await page.locator(`#agnes-spa ${link}:visible`).first().click()
          await expect(page).toHaveURL(pathOf(lands))
          await expect(page.locator('#agnes-spa h1').first()).toBeVisible()
          expect(await sameDocument(page), 'the link reloaded the document').toBe(on)
        })
      }
    })

    test('401 from a request outside the API client goes to login', async ({ page }) => {
      test.skip(
        !on,
        'With the switch off a 401 is not sent to login from any request; each shows its own error, as before.',
      )
      const { path } = await ensureTable(page)
      await openPage(page, path)
      let next: string | null = null
      page.on('request', (request) => {
        const url = new URL(request.url())
        if (request.isNavigationRequest() && url.pathname === '/login')
          next = url.searchParams.get('next')
      })
      await page.route('**/api/v2/sample/**', (route) =>
        route.fulfill({
          status: 401,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Not authenticated' }),
        }),
      )
      await page.getByRole('button', { name: 'Preview data' }).click()
      await expect.poll(() => next, { message: 'the 401 did not go to login' }).toBe(path)
    })
  })
}

const statePage = (page: Page) => page.locator('#agnes-spa .state-page').first()

async function expectServedRefusal(page: Page, target: string, on: boolean): Promise<void> {
  await page.goto(target)
  await expect(page.getByRole('heading', { name: REFUSED }).first()).toBeVisible()
  const served = (await statePage(page).textContent()) ?? ''
  const servedTitle = await page.title()
  await openPage(page, '/home')
  await clientNavigate(page, target)
  await expect(statePage(page)).toHaveText(served)
  await expect(page).toHaveTitle(servedTitle)
  expect(await sameDocument(page), 'the refusal reloaded the document').toBe(on)
}

function pathOf(target: string): RegExp {
  const escaped = target.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return new RegExp(`^[^/]*//[^/]+${escaped}(?:[?#].*)?$`)
}

function skipReason(target: Skippable): string {
  return typeof target === 'string' ? '' : target.skip
}

async function ensurePrivatePackage(page: Page): Promise<void> {
  const listed = await page.request.get('/api/admin/data-packages?limit=5000')
  if (!listed.ok()) throw new Error(`list packages: ${listed.status()}`)
  if (((await listed.json()) as { slug: string }[]).some((p) => p.slug === PRIVATE_PACKAGE)) return
  const made = await page.request.post('/api/admin/data-packages', {
    data: { name: 'Nav smoke private package', slug: PRIVATE_PACKAGE, description: 'Not shared.' },
  })
  if (made.status() !== 201)
    throw new Error(`create package: ${made.status()} ${await made.text()}`)
}
