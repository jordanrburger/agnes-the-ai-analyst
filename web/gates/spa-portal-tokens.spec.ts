import { expect, test, type Page } from '@playwright/test'
import { loadManifest } from './lib/manifest'
import { gotoSettled } from './lib/render'

const PATH = '/admin/data-packages'
const entry = loadManifest().pages.find((p) => p.path === PATH)
const TOKENS = [
  '--popover',
  '--popover-foreground',
  '--background',
  '--foreground',
  '--primary',
  '--border',
  '--radius-md',
]

interface Read {
  mount: Record<string, string>
  menu: Record<string, string>
}

async function readBodyLevelMenu(page: Page, theme: string): Promise<Read> {
  return page.evaluate(
    ({ theme, tokens }) => {
      document.documentElement.dataset.theme = theme
      const wrapper = document.createElement('div')
      wrapper.setAttribute('data-radix-popper-content-wrapper', '')
      const menu = document.createElement('div')
      menu.className = 'tailwindcss-preflight'
      menu.setAttribute('role', 'menu')
      wrapper.append(menu)
      document.body.append(wrapper)
      const pick = (el: Element) => {
        const cs = getComputedStyle(el)
        return Object.fromEntries(tokens.map((t) => [t, cs.getPropertyValue(t).trim()]))
      }
      const read = {
        mount: pick(document.getElementById('agnes-spa')!),
        menu: pick(menu),
      }
      wrapper.remove()
      return read
    },
    { theme, tokens: TOKENS },
  )
}

test.describe('a design-system layer portalled into <body> wears the page theme', () => {
  test('light and dark tokens reach a menu outside #agnes-spa', async ({ page }) => {
    expect(entry, `${PATH} is missing from gates/pages.json`).toBeDefined()
    await gotoSettled(page, PATH, entry!)
    const lightTheme =
      (await page.evaluate(() => document.documentElement.dataset.theme)) ?? 'paper'

    const light = await readBodyLevelMenu(page, lightTheme)
    const dark = await readBodyLevelMenu(page, 'dark')

    expect(
      light.menu,
      'light: the body-level menu fell back to the design system stock tokens',
    ).toEqual(light.mount)
    expect(
      dark.menu,
      'dark: the body-level menu fell back to the design system stock tokens',
    ).toEqual(dark.mount)
    expect(dark.mount['--popover'], 'the dark palette never applied to the mount').not.toEqual(
      light.mount['--popover'],
    )
  })
})
