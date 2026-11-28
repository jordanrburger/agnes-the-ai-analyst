import { describe, expect, it } from 'vitest'
import { usesIn } from './fieldHelp'

describe('usesIn', () => {
  it('names the bindings and step results a text refers to, once each', () => {
    const titles = new Map([['draft', 'Draft summary']])
    expect(
      usesIn(
        'Hi $bindings.recipient, $bindings.sender_person $draft.output.body $bindings.recipient',
        titles,
      ),
    ).toEqual(['Recipient', 'Sender person', 'Result of Draft summary'])
    expect(usesIn('$run.input.x and plain text', titles)).toEqual([])
  })
})
