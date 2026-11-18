import { describe, expect, it } from 'vitest'
import { greetingFor } from './welcomeGreeting'

describe('greetingFor', () => {
  it('names the brand and promises sources without the retired word', () => {
    const text = greetingFor('Cuesta IQ')
    expect(text).toContain('**Cuesta IQ**')
    expect(text).toContain('data and documents')
    expect(text).not.toMatch(/stack/i)
  })
})
