import { TooltipProvider } from '@keboola/design'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AnswerMarkdown } from './AnswerMarkdown'
import { StreamSealingContext } from './streamSealing'
import { AnswerBubblesContext, TextBubble } from './TextBubble'

const ANSWER =
  'Revenue is up 6% on last week.\n\nWeek | Revenue\n---|---\n48 | 412\n\nTwo renewals drove it, see [the report][r].\n\n[r]: https://example.com/report'

const CODE_LAST =
  'Run the [report script][r].\n\n[r]: <https://example.com/a(b)> "Q4 \\\\"\n\n```py\nprint(1)'

const answer = (bubbles: boolean, sealing = true, text = ANSWER) => (
  <TooltipProvider>
    <StreamSealingContext.Provider value={sealing}>
      <AnswerBubblesContext.Provider value={bubbles}>
        <TextBubble>
          <AnswerMarkdown text={text} streaming={false} />
        </TextBubble>
      </AnswerBubblesContext.Provider>
    </StreamSealingContext.Provider>
  </TooltipProvider>
)

const inBubble = (element: Element) => element.closest('[data-answer-bubble]') !== null

describe('TextBubble', () => {
  it.each([true, false])(
    'puts the text of an agent answer in bubbles and keeps the table outside them (sealing %s)',
    async (sealing) => {
      render(answer(true, sealing))
      const link = await screen.findByRole('link', { name: /^the report\b/ })
      expect(inBubble(screen.getByText('Revenue is up 6% on last week.'))).toBe(true)
      expect(inBubble(link)).toBe(true)
      expect(inBubble(screen.getByRole('table'))).toBe(false)
    },
  )

  it('keeps link definitions hidden and out of a code block the answer ends in', async () => {
    render(answer(true, false, CODE_LAST))
    expect(await screen.findByRole('link', { name: /^report script\b/ })).toBeTruthy()
    expect(screen.queryByText(/\[r\]:/)).toBeNull()
    expect(document.querySelector('code')?.textContent?.trim()).toBe('print(1)')
  })

  it('keeps a chat answer as plain text', () => {
    render(answer(false))
    expect(document.querySelector('[data-answer-bubble]')).toBeNull()
  })
})
