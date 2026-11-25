import { describe, expect, it } from 'vitest'
import {
  askFromFrame,
  currentScheme,
  frameAskAllowed,
  frameOrigin,
  frameTarget,
  isReadyFromFrame,
  pinnableTabs,
  tabsOf,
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
  })

  it('recognises the ready message', () => {
    expect(isReadyFromFrame({ type: 'agnes:ready' })).toBe(true)
    expect(isReadyFromFrame({ type: 'agnes:ask' })).toBe(false)
    expect(isReadyFromFrame(null)).toBe(false)
  })
})

describe('frameAskAllowed', () => {
  it('lets one question through at a time and spaces them out', () => {
    expect(frameAskAllowed(10_000, 0, false)).toBe(true)
    expect(frameAskAllowed(10_000, 6_000, false)).toBe(false)
    expect(frameAskAllowed(10_000, 0, true)).toBe(false)
  })
})
