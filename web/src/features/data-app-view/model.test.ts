import { describe, expect, it } from 'vitest'
import {
  askFromFrame,
  commandMessage,
  commandResultFromFrame,
  confirmationLine,
  uiCommandsFrom,
  currentScheme,
  frameAskAllowed,
  frameOrigin,
  frameTarget,
  isReadyFromFrame,
  frameNavigates,
  navigateMessage,
  locationFromFrame,
  locationLabel,
  agnesSearch,
  passKey,
  passParams,
  pinnableTabs,
  tabsOf,
  withPass,
} from './model'

const pathApp = { url: '/apps/my-app/', slug: 'my-app', myRole: 'owner' }
const subApp = { url: 'https://my-app.apps.example.test/', slug: 'my-app', myRole: 'viewer' }

describe('frameTarget', () => {
  it('serves the root and declared paths under the app', () => {
    expect(frameTarget(pathApp, '')).toEqual({ mode: 'preview', src: '/apps/my-app/' })
    expect(frameTarget(pathApp, '/orders?x=1')).toEqual({
      mode: 'preview',
      src: '/apps/my-app/orders?x=1',
    })
  })
  it('never leaves the app', () => {
    for (const bad of ['../other', '%2e%2e/other', '%2E%2e%2fother', 'https://evil.test', 'a\\b']) {
      expect(frameTarget(pathApp, bad)).toEqual({ mode: 'preview', src: '/apps/my-app/' })
    }
  })
  it('puts an app with an address of its own on that origin, for any viewer', () => {
    expect(frameTarget(subApp, '/orders')).toEqual({
      mode: 'isolated',
      src: 'https://my-app.apps.example.test/orders',
    })
  })
  it('shows a path-prefix app inside Agnes only to its owner', () => {
    expect(frameTarget({ ...pathApp, myRole: 'viewer' }, '')).toEqual({ mode: 'owner_only' })
    expect(frameTarget({ ...pathApp, myRole: 'admin' }, '')).toEqual({ mode: 'owner_only' })
  })
})

describe('tabsOf', () => {
  it('has no tabs when the app declares none', () => {
    expect(tabsOf([], 'App')).toEqual([])
  })
  it('puts the app root first', () => {
    expect(tabsOf([{ id: 'a', label: 'A', path: '/a' }], 'App').map((t) => t.id)).toEqual([
      '_root',
      'a',
    ])
  })
})

describe('pinnableTabs', () => {
  it('skips the root and stops at eight', () => {
    const declared = tabsOf(
      Array.from({ length: 10 }, (_, i) => ({ id: `t${i}`, label: `T${i}`, path: `/t${i}` })),
      'App',
    )
    const tabs = pinnableTabs(declared)
    expect(tabs).toHaveLength(8)
    expect(tabs[0]).toEqual({ id: 't0', label: 'T0' })
  })
  it('is empty for an app with no tabs', () => {
    expect(pinnableTabs(tabsOf([], 'App'))).toEqual([])
  })
})

describe('askFromFrame', () => {
  it('reads a question posted by the framed app', () => {
    expect(askFromFrame({ type: 'agnes:ask', question: '  Why did margin drop?  ' })).toBe(
      'Why did margin drop?',
    )
  })

  it('ignores anything else', () => {
    expect(askFromFrame(null)).toBeNull()
    expect(askFromFrame('agnes:ask')).toBeNull()
    expect(askFromFrame({ type: 'other', question: 'hi' })).toBeNull()
    expect(askFromFrame({ type: 'agnes:ask', question: '   ' })).toBeNull()
  })

  it('caps the length', () => {
    expect(askFromFrame({ type: 'agnes:ask', question: 'x'.repeat(5000) })).toHaveLength(4000)
  })
})

describe('frameOrigin', () => {
  it('uses the app origin when isolated and the page origin otherwise', () => {
    expect(frameOrigin('https://app.example.com/x', 'https://agnes.example.com')).toBe(
      'https://app.example.com',
    )
    expect(frameOrigin('', 'https://agnes.example.com')).toBe('https://agnes.example.com')
  })
})

describe('frame theme', () => {
  it('follows the page theme and falls back to the system setting', () => {
    const root = document.createElement('div')
    expect(currentScheme(root, true)).toBe('dark')
    expect(currentScheme(root, false)).toBe('light')
    root.dataset.theme = 'light'
    expect(currentScheme(root, true)).toBe('light')
    root.dataset.theme = 'dark'
    expect(currentScheme(root, false)).toBe('dark')
    root.dataset.theme = 'paper'
    expect(currentScheme(root, true)).toBe('light')
    root.dataset.theme = 'blue'
    expect(currentScheme(root, true)).toBe('light')
  })

  it('recognises the ready message', () => {
    expect(isReadyFromFrame({ type: 'agnes:ready' })).toBe(true)
    expect(isReadyFromFrame({ type: 'agnes:ask' })).toBe(false)
    expect(isReadyFromFrame(null)).toBe(false)
  })

  it('switches pages in place only for an app that says it can', () => {
    expect(frameNavigates({ type: 'agnes:ready', navigate: true })).toBe(true)
    expect(frameNavigates({ type: 'agnes:ready' })).toBe(false)
    expect(frameNavigates({ type: 'agnes:ready', navigate: 'yes' })).toBe(false)
    expect(frameNavigates({ type: 'agnes:location', navigate: true })).toBe(false)
    expect(navigateMessage('cash-flow', '/app/cash-flow')).toEqual({
      type: 'agnes:navigate',
      tab: 'cash-flow',
      path: '/app/cash-flow',
    })
  })
})

describe('frameAskAllowed', () => {
  it('lets one question through at a time and spaces them out', () => {
    expect(frameAskAllowed(10_000, 0, false)).toBe(true)
    expect(frameAskAllowed(10_000, 6_000, false)).toBe(false)
    expect(frameAskAllowed(10_000, 0, true)).toBe(false)
  })
})

describe('ui commands', () => {
  const raw = {
    id: 'c1',
    target: 'send',
    kind: 'click',
    description: 'Send reminders',
    destructive: true,
    parameters: { n: 1 },
    agent: 'Finance agent',
    expires_in: 15,
  }
  it('keeps well-formed commands and drops the rest', () => {
    const commands = uiCommandsFrom({ commands: [raw, { id: 'c2', target: 'x', kind: 'eval' }, 7] })
    expect(commands).toHaveLength(1)
    expect(confirmationLine(commands[0]!)).toBe('Finance agent wants to: Send reminders')
    expect(uiCommandsFrom(null)).toEqual([])
  })
  it('sends the app only the declared fields', () => {
    expect(commandMessage(uiCommandsFrom({ commands: [raw] })[0]!)).toEqual({
      type: 'agnes:command',
      id: 'c1',
      target: 'send',
      kind: 'click',
      parameters: { n: 1 },
    })
  })
  it('accepts only the answer for the command that is waiting', () => {
    const answer = {
      type: 'agnes:command-result',
      id: 'c1',
      ok: true,
      message: 'ok',
      result: { a: 1 },
    }
    expect(commandResultFromFrame(answer, 'c1')).toEqual({
      ok: true,
      message: 'ok',
      result: { a: 1 },
    })
    expect(commandResultFromFrame(answer, 'c2')).toBeNull()
    expect(commandResultFromFrame({ ...answer, ok: 'yes' }, 'c1')).toBeNull()
    expect(commandResultFromFrame({ ...answer, type: 'agnes:ask' }, 'c1')).toBeNull()
  })
})

describe('locationFromFrame', () => {
  it('reads the page the app moved to and ignores other messages', () => {
    expect(
      locationFromFrame({
        type: 'agnes:location',
        tab: 'balance-sheet',
        title: ' Balance  sheet ',
        period: 'Oct 2026',
        company: 7,
      }),
    ).toEqual({
      tab: 'balance-sheet',
      title: 'Balance sheet',
      period: 'Oct 2026',
      company: null,
      params: null,
    })
    expect(locationFromFrame({ type: 'agnes:ready' })).toBeNull()
    expect(locationFromFrame('agnes:location')).toBeNull()
    expect(locationFromFrame({ type: 'agnes:location', tab: 'x'.repeat(129) })?.tab).toBeNull()
  })
})

describe('location params', () => {
  it("keeps the app's plain parameters and drops Agnes's own keys and anything unsafe", () => {
    expect(
      locationFromFrame({
        type: 'agnes:location',
        tab: 'closing',
        params: {
          lens: 'checks',
          entity: 'ACME',
          tab: 'other',
          flag: 'f1',
          ask: 'hi',
          chat: 'c1',
          next: 'https://example.com/?x=1',
          Upper: 'x',
          count: 3,
        },
      })?.params,
    ).toEqual({ lens: 'checks', entity: 'ACME' })
  })

  it('tells "the app said nothing" (null) from "the app has no parameters here" ({})', () => {
    expect(locationFromFrame({ type: 'agnes:location', tab: 'closing' })?.params).toBeNull()
    expect(
      locationFromFrame({ type: 'agnes:location', tab: 'closing', params: ['x'] })?.params,
    ).toBeNull()
    expect(
      locationFromFrame({ type: 'agnes:location', tab: 'closing', params: {} })?.params,
    ).toEqual({})
  })

  it('keeps at most five parameters', () => {
    const many = Object.fromEntries(Array.from({ length: 8 }, (_, i) => [`p${i}`, 'v']))
    expect(Object.keys(passParams(many) ?? {})).toHaveLength(5)
  })
})

describe('address round-trip', () => {
  it('opens the tab at the step the address carries, the tab path winning on a clash', () => {
    expect(withPass('/app/closing', { lens: 'checks' })).toBe('/app/closing?lens=checks')
    expect(withPass('/app/financials?lens=income#top', { lens: 'checks', entity: 'ACME' })).toBe(
      '/app/financials?lens=income&entity=ACME#top',
    )
    expect(withPass('/app/closing', undefined)).toBe('/app/closing')
    // The tab's own query keeps its spelling, so a slash in it isn't encoded into a refused path.
    expect(withPass('/report?period=2026/10', { lens: 'checks' })).toBe(
      '/report?period=2026/10&lens=checks',
    )
    expect(frameTarget(pathApp, withPass('/report?period=2026/10', { lens: 'checks' }))).toEqual({
      mode: 'preview',
      src: '/apps/my-app/report?period=2026/10&lens=checks',
    })
    expect(withPass('/report?period=2026/10', { period: '2026-11' })).toBe('/report?period=2026/10')
    expect(withPass('/report?', { lens: 'checks' })).toBe('/report?lens=checks')
    // An app without declared pages opens its root with the step.
    expect(withPass('', { lens: 'checks' })).toBe('?lens=checks')
    expect(frameTarget(pathApp, withPass('', { lens: 'checks' }))).toEqual({
      mode: 'preview',
      src: '/apps/my-app/?lens=checks',
    })
  })

  it("mirrors the app's step into Agnes's address and hands it back on reload", () => {
    // The app reports where it is…
    const reported = locationFromFrame({
      type: 'agnes:location',
      tab: 'closing',
      params: { lens: 'reconcile', entity: 'ACME' },
    })!
    // …Agnes writes it next to its own keys, replacing the parameters of the step before…
    const before = { tab: 'closing', chat: 'c1', flag: 'f1', lens: 'checks', focus: 'ACME' }
    const address = { ...agnesSearch(before), tab: 'closing', ...reported.params }
    expect(address).toEqual({
      tab: 'closing',
      chat: 'c1',
      flag: 'f1',
      lens: 'reconcile',
      entity: 'ACME',
    })
    // …and a reload or a shared link of that address opens the app on the same step.
    const query = new URLSearchParams(address as Record<string, string>).toString()
    const reopened = passParams(Object.fromEntries(new URLSearchParams(query)))
    expect(withPass('/app/closing', reopened)).toBe('/app/closing?lens=reconcile&entity=ACME')
  })

  it('compares parameter sets regardless of order', () => {
    expect(passKey({ b: '2', a: '1' })).toBe(passKey({ a: '1', b: '2' }))
    expect(passKey(undefined)).toBe('')
    expect(passKey({ a: '1' })).not.toBe(passKey({ a: '2' }))
  })
})

describe('locationLabel', () => {
  it('names the page with its period and company when the app says them', () => {
    expect(locationLabel('Cash flow', null)).toBe('Cash flow')
    expect(
      locationLabel('Cash flow', {
        tab: 'cash-flow',
        title: 'Cash management',
        period: 'Oct 2026',
        company: 'Group',
        params: null,
      }),
    ).toBe('Cash management · Oct 2026 · Group')
  })
})
