import { afterEach, describe, expect, it, vi } from 'vitest'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetModules()
})

const V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

describe('randomUUID polyfill', () => {
  it('gives crypto.randomUUID to a plain-http origin, where browsers leave it out', async () => {
    const insecure = { getRandomValues: crypto.getRandomValues.bind(crypto) }
    vi.stubGlobal('crypto', insecure)
    await import('./randomUuidPolyfill')
    const ids = new Set(Array.from({ length: 50 }, () => crypto.randomUUID()))
    expect(ids.size).toBe(50)
    for (const id of ids) expect(id).toMatch(V4)
  })
})
