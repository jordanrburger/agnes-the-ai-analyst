import { describe, expect, it } from 'vitest'
import { frameTarget, pinnableTabs, tabsOf } from './model'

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
