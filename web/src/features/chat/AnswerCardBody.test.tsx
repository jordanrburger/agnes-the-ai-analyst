import { TooltipProvider } from '@keboola/design'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AnswerCardBody } from './AnswerCardBody'
import { linkBulletSources, splitHeadline, type AnswerCardData } from './answerCard'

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
  it('leads with the answer, then the number tile, the bullets and what it is based on', async () => {
    const onOpen = vi.fn()
    render(
      <TooltipProvider>
        <AnswerCardBody
          card={card}
          text={
            'Revenue was €4.82M in Q3 2026, up 6% on Q2.\n\n- Retail drove the growth [source: crm_opportunities]\n- Wholesale fell [source: nowhere]'
          }
          chooser="Agnes"
          claims={[{ kind: 'table', ref: 'crm_opportunities', verified: true }]}
          citations={{ onOpen }}
          anchor="m1"
        />
      </TooltipProvider>,
    )

    const tile = screen.getByRole('article')
    expect(within(tile).getByText('€4.82M')).toBeInTheDocument()
    expect(tile.compareDocumentPosition(screen.getByText('Retail drove the growth'))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    )
    const basedOn = screen.getByRole('region', { name: 'Based on' })
    expect(within(basedOn).getByText(/EU only/)).toBeInTheDocument()
    expect(within(basedOn).getByText(/without intercompany/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'crm_opportunities' }))
    expect(onOpen).toHaveBeenCalledWith(
      { kind: 'table', ref: 'crm_opportunities', verified: true },
      expect.any(String),
    )
  })
})

describe('splitHeadline', () => {
  it('takes the first sentence, never inside emphasis, and stops before a list', () => {
    expect(splitHeadline('Revenue reached €4.82M. Wholesale fell.\n\n- Retail grew')).toEqual({
      headline: 'Revenue reached €4.82M.',
      rest: 'Wholesale fell.\n\n- Retail grew',
    })
    expect(splitHeadline('**Revenue rose. Growth came from retail.**')?.headline).toBe(
      '**Revenue rose. Growth came from retail.**',
    )
    expect(splitHeadline('Revenue in the U.S. rose 6%. Wholesale fell.')?.headline).toBe(
      'Revenue in the U.S. rose 6%.',
    )
    expect(splitHeadline('*Revenue rose. Growth came from retail.*')?.headline).toBe(
      '*Revenue rose. Growth came from retail.*',
    )
    expect(splitHeadline('Revenue was €4.82M.\n- Retail grew')?.rest).toBe('- Retail grew')
  })
})

describe('linkBulletSources', () => {
  const claims = [{ kind: 'table' as const, ref: 'orders', verified: true }]

  it('keeps trailing bracketed notes and leaves code fences untouched', () => {
    const linked = linkBulletSources('- Sales rose [source: orders] [estimated]', claims)
    expect(linked.markdown).toMatch(/\(#answer-source-0\) \[estimated\]$/)
    expect(linked.cited).toHaveLength(1)
    expect(linkBulletSources('- Sales rose [source: nowhere] [estimated]', claims).markdown).toBe(
      '- Sales rose [estimated]',
    )
    const fenced = '```\n~~~\n- x [source: orders]\n```'
    expect(linkBulletSources(fenced, claims)).toEqual({ markdown: fenced, cited: [] })
  })
})
