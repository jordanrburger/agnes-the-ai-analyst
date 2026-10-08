import { describe, expect, it } from 'vitest'
import { legacyHandoffUrl } from './routes/__root'

describe('legacyHandoffUrl', () => {
  it('keeps the query and the fragment', () => {
    expect(legacyHandoffUrl('/admin/tables', '?q=orders', '#row-7')).toBe(
      '/admin/tables?q=orders#row-7',
    )
  })

  it('is just the path when there is neither', () => {
    expect(legacyHandoffUrl('/admin/tables', '', '')).toBe('/admin/tables')
  })
})
