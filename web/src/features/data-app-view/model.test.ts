import { describe, expect, it } from 'vitest'
import { framePath, tabsOf } from './model'

describe('framePath', () => {
  it('serves the root and declared paths under the app', () => {
    expect(framePath('my-app', '')).toBe('/apps/my-app/')
    expect(framePath('my-app', '/orders?x=1')).toBe('/apps/my-app/orders?x=1')
  })
  it('never leaves the app', () => {
    expect(framePath('my-app', '../other')).toBe('/apps/my-app/')
    expect(framePath('my-app', 'https://evil.test')).toBe('/apps/my-app/')
    expect(framePath('my-app', '//evil.test/x')).toBe('/apps/my-app/evil.test/x')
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
