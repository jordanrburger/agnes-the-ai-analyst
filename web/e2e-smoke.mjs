import { chromium } from '@playwright/test'
import fs from 'node:fs'
const pat = fs.readFileSync('/Users/cj/Work/Keboola/worktrees-agnes/teag-1577/.bench-runs/instance/pat','utf8').trim()
const b = await chromium.launch()
const ctx = await b.newContext({ viewport:{width:1440,height:900}, extraHTTPHeaders:{Authorization:`Bearer ${pat}`} })
const p = await ctx.newPage()
await p.goto('http://127.0.0.1:9365/agents', {waitUntil:'networkidle'})
await p.screenshot({path: process.env.TMPDIR+'/karel-1577/shots/smoke.png'})
console.log(p.url(), (await p.title()))
await b.close()
