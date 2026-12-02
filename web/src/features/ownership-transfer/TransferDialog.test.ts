import { describe, expect, it } from 'vitest'
import { offerFacts } from './TransferDialog'

describe('offerFacts', () => {
  it('names the picked person by first name', () => {
    expect(
      offerFacts({ id: 'u_j', email: 'jakub@example.com', name: 'Jakub Král' }, 'Agnes'),
    ).toEqual([
      'Nothing changes until Jakub accepts.',
      'You stay as an Editor.',
      'Jakub takes it as it is when they accept, with its sharing and live data.',
      'Jakub gets the title and your message by email and in Agnes.',
    ])
  })

  it('speaks of the new owner before anyone is picked', () => {
    const facts = offerFacts(null, 'Agnes')
    expect(facts[0]).toBe('Nothing changes until the new owner accepts.')
    expect(facts[3]).toBe('The new owner gets the title and your message by email and in Agnes.')
  })

  it('falls back to the email when the person has no name', () => {
    expect(offerFacts({ id: 'u_x', email: 'x@example.com', name: null }, 'Agnes')[0]).toBe(
      'Nothing changes until x@example.com accepts.',
    )
  })
})
