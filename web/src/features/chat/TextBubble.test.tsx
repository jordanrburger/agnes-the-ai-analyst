import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AnswerMarkdown } from './AnswerMarkdown'
import { AnswerBubblesContext, TextBubble } from './TextBubble'

const ANSWER =
  'Revenue is up 6% on last week.\n\n| Week | Revenue |\n|---|---|\n| 48 | 412 |\n\nTwo renewals drove it.\n'

const answer = (bubbles: boolean) => (
  <AnswerBubblesContext.Provider value={bubbles}>
    <TextBubble>
      <AnswerMarkdown text={ANSWER} streaming={false} />
    </TextBubble>
  </AnswerBubblesContext.Provider>
)

describe('TextBubble', () => {
  it('puts the text of an agent answer in bubbles and keeps the table outside them', async () => {
    render(answer(true))
    await screen.findByText('Two renewals drove it.')
    expect(
      screen.getByText('Revenue is up 6% on last week.').closest('[data-answer-bubble]'),
    ).not.toBeNull()
    expect(
      screen.getByText('Two renewals drove it.').closest('[data-answer-bubble]'),
    ).not.toBeNull()
    expect(screen.getByRole('table').closest('[data-answer-bubble]')).toBeNull()
  })

  it('keeps a chat answer as plain text', () => {
    render(answer(false))
    expect(document.querySelector('[data-answer-bubble]')).toBeNull()
  })
})
