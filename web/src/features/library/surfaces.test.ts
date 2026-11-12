import { describe, expect, it } from 'vitest'
import { entry, SECTION } from './fixtures'
import { inSurface } from './state'

const at = (key: string) => entry(`${key}-1`, {}, { section: { ...SECTION, key } })

describe('Library and Plugins surfaces', () => {
  it('keeps knowledge in the Library and capabilities in Plugins', () => {
    for (const key of ['data_package', 'files', 'memory_domain', 'recipe']) {
      expect(inSurface('library', at(key))).toBe(true)
      expect(inSurface('plugins', at(key))).toBe(false)
    }
    for (const key of ['skill', 'plugin', 'mcp_source']) {
      expect(inSurface('library', at(key))).toBe(false)
      expect(inSurface('plugins', at(key))).toBe(true)
    }
    expect(inSurface('library', at('data_app'))).toBe(false)
    expect(inSurface('plugins', at('data_app'))).toBe(false)
  })
})
