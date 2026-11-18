import { describe, expect, it } from 'vitest'
import { chatErrorCopy } from './errorCopy'

describe('unknown command copy', () => {
  it('points at the Library without the retired stack word', () => {
    const text = chatErrorCopy('Cuesta IQ', 'unknown command: /plan-trip', '')
    expect(text).toContain('/plan-trip')
    expect(text).not.toMatch(/stack/i)
  })
})
