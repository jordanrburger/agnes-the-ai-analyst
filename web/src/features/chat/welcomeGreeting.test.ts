import { describe, expect, it } from 'vitest'
import { greetingFor } from './welcomeGreeting'

describe('greetingFor', () => {
  it('names the brand and promises sources without the retired word', () => {
    const text = greetingFor('Cuesta IQ')
    expect(text).toContain('**Cuesta IQ**')
    expect(text).toContain('What would you like to know?')
    expect(text).not.toMatch(/stack/i)
  })
})
