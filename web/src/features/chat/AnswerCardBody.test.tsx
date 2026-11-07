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

describe('AnswerCardBody', () => {
  it('leads with the answer, then the number tile, the bullets and what it is based on', () => {
    render(
      <TooltipProvider>
        <AnswerCardBody
          card={card}
          text={'Revenue was €4.82M in Q3 2026, up 6% on Q2.\n\n- Retail drove the growth\n- Wholesale fell'}
          claims={[{ kind: 'metric', ref: 'finance/net_revenue', verified: true }]}
          chooser="Agnes"
        />
      </TooltipProvider>,
    )

    expect(screen.getByText('Revenue was €4.82M in Q3 2026, up 6% on Q2.')).toBeInTheDocument()
    const tile = screen.getByRole('article')
    expect(within(tile).getByRole('heading', { name: 'Net revenue · Q3 2026' })).toBeInTheDocument()
    expect(within(tile).getByText('€4.82M')).toBeInTheDocument()
    expect(within(tile).getByText('↓ 3% vs plan')).toBeInTheDocument()
    expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Retail drove the growth',
      'Wholesale fell',
    ])
    const basedOn = screen.getByRole('region', { name: 'Based on' })
    expect(
      within(basedOn).getByText(
        'Based on: Metric: finance/net_revenue · Q3 2026 · Compared with Q2 2026 · EU only',
      ),
    ).toBeInTheDocument()
    expect(within(basedOn).getByText('Agnes chose: without intercompany')).toBeInTheDocument()
  })
})
