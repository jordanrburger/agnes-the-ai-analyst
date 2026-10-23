import { describe, expect, it } from 'vitest'
import { entry, SECTION } from './fixtures'
import { inSlice, inSurface, sliceOf } from './state'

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

  it('opens each surface on All and ignores the other surface’s kinds', () => {
    expect(sliceOf({}, 'library')).toBeNull()
    expect(sliceOf({}, 'plugins')).toBeNull()
    expect(sliceOf({ view: 'files' }, 'library')).toBe('files')
    expect(sliceOf({ view: 'connections' }, 'plugins')).toBe('connections')
    expect(sliceOf({ view: 'skills' }, 'library')).toBeNull()
    expect(sliceOf({ view: 'data' }, 'plugins')).toBeNull()
    expect(inSlice(null, at('files'))).toBe(true)
    expect(inSlice('memory', at('files'))).toBe(false)
  })
})
