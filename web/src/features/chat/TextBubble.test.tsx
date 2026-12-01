import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AnswerBubblesContext, TextBubble } from './TextBubble'

describe('TextBubble', () => {
  it('reads as plain text unless the conversation asks for bubbles', () => {
    const { rerender } = render(<TextBubble>Revenue grew 6%.</TextBubble>)
    expect(screen.getByText('Revenue grew 6%.').closest('[data-answer-bubble]')).toBeNull()

    rerender(
      <AnswerBubblesContext.Provider value={true}>
        <TextBubble>Revenue grew 6%.</TextBubble>
      </AnswerBubblesContext.Provider>,
    )
    expect(screen.getByText('Revenue grew 6%.').closest('[data-answer-bubble]')).not.toBeNull()
  })
})
