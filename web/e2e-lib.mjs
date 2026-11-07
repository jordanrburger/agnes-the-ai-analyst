import { chromium } from '@playwright/test'
import fs from 'node:fs'
const dir = '/Users/cj/Work/Keboola/worktrees-agnes/teag-1577/.bench-runs/instance/'
export const BASE = 'http://127.0.0.1:9365'
export const OUT = process.env.TMPDIR + '/karel-1577/shots/'
export async function session(viewport = { width: 1440, height: 900 }) {
  const pw = fs.readFileSync(dir + 'admin.pw', 'utf8').trim()
  const r = await fetch(BASE + '/auth/token', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: 'bench-owner@bench.invalid', password: pw }) })
  const { access_token } = await r.json()
  const browser = await chromium.launch()
  const ctx = await browser.newContext({ viewport })
  await ctx.addCookies([{ name: 'access_token', value: access_token, url: BASE }])
  return { browser, ctx, page: await ctx.newPage() }
}
