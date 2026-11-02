import { describe, expect, it } from 'vitest'
import { missingMemory } from './missingMemory'

describe('/corporate-memory for a caller with no memory', () => {
  it('explains Memory when the requested Memory section is absent', () => {
    expect(missingMemory(['files'], 'memory_domain', false, false)).not.toBeNull()
    expect(missingMemory(['files'], 'memory_domain', true, false)?.action?.href).toBe(
      '/admin/improvement/items',
    )
    expect(missingMemory(['files', 'memory_domain'], 'memory_domain', false, false)).toBeNull()
    expect(missingMemory(['files'], undefined, false, false)).toBeNull()
    expect(missingMemory(['files'], 'memory_domain', false, true)).toBeNull()
  })
})
