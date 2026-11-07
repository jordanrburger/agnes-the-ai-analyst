import { TooltipProvider } from '@keboola/design'
import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AnswerCardBody } from './AnswerCardBody'
import type { AnswerCardData } from './answerCard'

const card: AnswerCardData = {
  label: 'Net revenue',
  value: '€4.82M',
  change: '↑ 6% vs Q2 | ↓ 3% vs plan',
  period: 'Q3 2026',
  compare: 'Q2 2026',
  filters: [
    { text: 'without intercompany', origin: 'judgment' },
    { text: 'EU only', origin: 'user' },
  ],
  data_as_of: null,
}

const renderBody = (text: string, headline: string | null) =>
  render(
    <TooltipProvider>
      <AnswerCardBody card={{ ...card, headline }} text={text} chooser="Agnes" />
    </TooltipProvider>,
  )

const ANSWER =
  'Revenue was €4.82M in Q3 2026, up 6% on Q2.\n\n- Retail drove the growth\n- Wholesale fell'

describe('AnswerCardBody', () => {
  it('shows the answer, the number tile, the bullets and what it is based on', () => {
    renderBody(ANSWER, 'Revenue was €4.82M in Q3 2026, up 6% on Q2.')

    const answer = screen.getByText(/Revenue was/)
    const bullet = screen.getByText('Retail drove the growth')
    expect(answer.compareDocumentPosition(bullet) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(within(screen.getByRole('article')).getByText('€4.82M')).toBeInTheDocument()
    const basedOn = screen.getByRole('region', { name: 'Based on' })
    expect(within(basedOn).getByText(/EU only/)).toBeInTheDocument()
    expect(within(basedOn).getByText(/without intercompany/)).toBeInTheDocument()
  })

  it.each([null, 'A sentence the answer does not start with.', 'Revenue was €4.82M'])(
    'shows the whole answer once when the headline is %s',
    (headline) => {
      renderBody(ANSWER, headline)

      expect(screen.getByText(/Revenue was €4.82M in Q3 2026/)).toBeInTheDocument()
      expect(screen.getAllByText(/Revenue was €4.82M in Q3 2026/)).toHaveLength(1)
      expect(screen.getByText('Wholesale fell')).toBeInTheDocument()
    },
  )

  it.each([
    ['Revenue was €4.82M in Q3 2026, up 6% on Q2', ANSWER],
    ['There were **3 orders.**', 'There were **3 orders.**\n\n- Two were returned'],
    ['There were 3 orders', 'There were 3 orders\n\n- Two were returned'],
  ])('puts the tile after the headline %s', (headline, text) => {
    renderBody(text, headline)

    const tile = within(screen.getByRole('article')).getByText('€4.82M')
    const first = screen.getByText(/^(Revenue was|There were)/)
    expect(first.compareDocumentPosition(tile) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })
})
