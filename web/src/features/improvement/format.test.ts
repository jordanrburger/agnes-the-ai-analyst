import { describe, expect, it } from 'vitest'
import { statusTone } from './format'

describe('proposal status tone', () => {
  it('reads closed proposals as settled, not as waiting on someone', () => {
    expect(statusTone('merged')).toBe('stopped')
    expect(statusTone('rejected')).toBe('stopped')
    expect(statusTone('unverified')).toBe('needs-you')
  })
})
