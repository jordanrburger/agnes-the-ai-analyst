import { chromium } from '@playwright/test'
import { readFileSync, mkdirSync } from 'node:fs'

const BASE = process.env.BASE
const OUT = process.env.OUT
const PASSWORD = readFileSync(process.env.PW_FILE, 'utf8').trim()
const MODE = process.env.MODE ?? 'on'
const THEME = process.env.THEME ?? 'light'
const WIDTH = Number(process.env.WIDTH ?? 1280)
const LITE = process.env.LITE === '1'
const TAG = `${MODE}-${THEME}-${WIDTH}`
mkdirSync(OUT, { recursive: true })

const log = (...a) => console.log('[e2e]', ...a)
const browser = await chromium.launch()
const context = await browser.newContext({ viewport: { width: WIDTH, height: 1000 }, colorScheme: THEME })
const page = await context.newPage()
const shot = async (name, target) => {
  const el = target ?? page.locator('[data-quick-card]').last()
  const box = await el.boundingBox().catch(() => null)
  if (box) {
    await page.evaluate(
      ({ x, y, w, h }) => {
        const d = document.createElement('div')
        d.id = 'e2e-hl'
        Object.assign(d.style, { position: 'fixed', left: `${x - 6}px`, top: `${y - 6}px`, width: `${w + 12}px`, height: `${h + 12}px`, border: '3px solid #e5484d', borderRadius: '14px', pointerEvents: 'none', zIndex: 99999 })
        document.body.appendChild(d)
      },
      { x: box.x, y: box.y, w: box.width, h: box.height },
    )
  }
  await page.screenshot({ path: `${OUT}/${TAG}-${name}.png` })
  await page.evaluate(() => document.getElementById('e2e-hl')?.remove())
  log('shot', name)
}
const box = page.getByRole('textbox', { name: 'Message' })
const newChat = async () => {
  await page.goto(`${BASE}/chat`)
  await box.waitFor({ timeout: 20000 })
}
const send = async (text) => {
  await box.click()
  await box.fill(text)
  for (let i = 0; i < 20; i += 1) {
    await box.press('Enter')
    await page.waitForTimeout(500)
    if ((await box.inputValue()) === '') return
  }
  throw new Error(`could not send ${text}`)
}
const card = page.locator('[data-quick-card]')
const settle = () => page.waitForTimeout(800)

try {
  await page.goto(`${BASE}/login`)
  await page.getByText(/Sign in with Email/i).first().click({ timeout: 15000 })
  await page.getByLabel(/email/i).first().fill('admin@verify.localhost')
  await page.getByLabel(/password/i).first().fill(PASSWORD)
  await page.getByRole('button', { name: /sign in|log in|continue/i }).first().click()
  await page.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 20000 })

  await newChat()
  await send('approval')
  if (MODE === 'off') {
    const pending = page.getByText(/needs your OK/).first()
    await pending.waitFor({ timeout: 30000 })
    await settle()
    log('quick cards:', await card.count(), 'dont-ask button:', await page.getByRole('button', { name: /don't ask again/ }).count())
    await shot('1-approval-open', pending.locator('xpath=ancestor::*[contains(@class,"rounded")][1]'))
    await page.getByRole('button', { name: /deny|don.t|cancel|no|keep/i }).last().click().catch(() => {})
    process.exit(0)
  }
  await card.waitFor({ timeout: 30000 })
  await settle()
  log('approval open; dont-ask button:', await page.getByRole('button', { name: /Allow for this chat/ }).count())
  await shot('1-approval-open')
  if (LITE) {
    await page.keyboard.press('Escape')
    await card.waitFor({ state: 'detached', timeout: 15000 })
    process.exit(0)
  }
  await page.keyboard.press('2')
  await card.waitFor({ state: 'detached', timeout: 15000 })
  await page.getByText(/scratch space cleared/).first().waitFor({ timeout: 20000 })
  log('allowed for this chat; record:', await page.getByText('You allowed for this chat').count())
  await shot('2-allowed-for-chat', page.getByText(/scratch space cleared/).first())
  await page.waitForTimeout(1500)
  await send('approval again')
  await page.getByText(/scratch space cleared/).nth(1).waitFor({ timeout: 30000 })
  log('second run without a card; cards now:', await card.count())
  await shot('3-second-run-no-card', page.getByText(/scratch space cleared/).nth(1))

  await newChat()
  await send('approval')
  await card.waitFor({ timeout: 30000 })
  await settle()
  await page.keyboard.press('3')
  await card.waitFor({ state: 'detached', timeout: 15000 })
  await page.waitForTimeout(500)
  log('3 denied; record:', await page.getByText('You declined').count())
  await shot('4-denied-3', page.getByText(/You declined/).first())

  await newChat()
  await send('planexit')
  await card.waitFor({ timeout: 30000 })
  await settle()
  log('plan card has no dont-ask:', await page.getByRole('button', { name: /don't ask again/ }).count())
  await page.keyboard.press('Escape')
  await card.waitFor({ state: 'detached', timeout: 15000 })
} catch (error) {
  log('FAILED', error.message)
  await page.screenshot({ path: `${OUT}/${TAG}-failure.png` })
  process.exitCode = 1
} finally {
  await browser.close()
}
