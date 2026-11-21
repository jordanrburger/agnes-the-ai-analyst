import { describe, expect, it } from 'vitest'
import { askQuestion } from './MonitoringHome'
import { draftMessage } from './TellSomeone'

describe('draftMessage', () => {
  it('greets the owner by first name and keeps the headline as its own sentence', () => {
    expect(
      draftMessage('Churned accounts', 'Above its usual range: 4 accounts left.', 'Petra Novak'),
    ).toBe(
      'Hi Petra, a heads-up on Churned accounts. Above its usual range: 4 accounts left. Do you know what’s behind it?',
    )
  })

  it('keeps proper nouns and skips greetings it cannot trust', () => {
    expect(draftMessage('MRR', 'Stripe revenue fell 8%.', '#finance')).toBe(
      'Hi, a heads-up on MRR. Stripe revenue fell 8%. Do you know what’s behind it?',
    )
    expect(draftMessage('MRR', 'MRR fell 8%', 'petra.novak')).toBe(
      'Hi, a heads-up on MRR. MRR fell 8%. Do you know what’s behind it?',
    )
  })

  it('does not repeat the name when the headline is the name', () => {
    expect(draftMessage('Above its usual range', 'Above its usual range.')).toBe(
      'Hi, a heads-up. Above its usual range. Do you know what’s behind it?',
    )
  })

  it('asks how the number is doing without a headline', () => {
    expect(draftMessage('New trials')).toBe(
      'Hi, could you take a look at New trials and tell me how it’s doing?',
    )
  })
})

describe('askQuestion', () => {
  it('asks what is behind a number with the last check in words, not ids', () => {
    expect(
      askQuestion(
        'Agnes',
        'Support tickets open',
        'Your numbers',
        'Down from last week, within range',
      ),
    ).toBe(
      'What’s behind “Support tickets open”? Agnes’s last check of it in “Your numbers” said: Down from last week, within range.',
    )
  })

  it('asks how a number is doing before its first check', () => {
    expect(askQuestion('Agnes', 'New trials', 'New trials', null)).toBe(
      'How is “New trials” doing? Agnes checks it.',
    )
  })
})
