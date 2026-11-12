import { describe, expect, it } from 'vitest'
import { acceptMap } from './mediaAccept'

describe('acceptMap', () => {
  it('keeps every extension and content type of the server list', () => {
    expect(acceptMap('.md,.pdf,application/pdf,image/png')).toEqual({
      'application/pdf': ['.md', '.pdf'],
      'image/png': [],
    })
  })

  it('accepts anything when the list is empty', () => {
    expect(acceptMap('')).toBeUndefined()
  })
})
