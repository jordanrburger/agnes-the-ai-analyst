import { test } from '@playwright/test'
import { markDocument, openPage, sameDocument, setClientNavigation } from './lib/navigation'

const PAGES = ['/home', '/artifacts', '/library', '/data-packages', '/admin', '/agents', '/settings/profile', '/admin/users', '/catalog/p/gates-detail-package', '/metric-catalog']

test('probe', async ({ page }) => {
  test.setTimeout(600_000)
  await setClientNavigation(page, true)
  for (const path of PAGES) {
    await openPage(page, path)
    const hrefs = await page.$$eval('#agnes-spa a[href^="/"]:not([target]):not([download])', (as) =>
      [...new Set(as.filter((a) => (a as HTMLElement).offsetParent).map((a) => a.getAttribute('href')!))].slice(0, 12),
    )
    for (const href of hrefs) {
      await openPage(page, path)
      const link = page.locator(`#agnes-spa a[href="${href}"]:visible`).first()
      if (!(await link.count())) continue
      const cls = await link.evaluate((a) => a.className + ' | ' + (a.closest('[class]')?.className ?? ''))
      await link.click({ timeout: 3000 }).catch(() => null)
      await page.waitForTimeout(700)
      const same = await sameDocument(page).catch(() => false)
      console.log(`${same ? 'CLIENT' : 'RELOAD'} ${path} -> ${href}  [${cls.slice(0, 80)}]`)
    }
  }
})
