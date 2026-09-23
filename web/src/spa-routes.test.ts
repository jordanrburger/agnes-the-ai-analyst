import { describe, expect, it } from 'vitest'
import manifest from '../spa-routes.json'

describe('web/spa-routes.json', () => {
  it('every path starts with / and is unique', () => {
    const paths = manifest.routes.map((r) => r.path)
    for (const p of paths) expect(p.startsWith('/')).toBe(true)
    expect(new Set(paths).size).toBe(paths.length)
  })
})
