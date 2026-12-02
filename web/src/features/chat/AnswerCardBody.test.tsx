import { TooltipProvider } from '@keboola/design'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AnswerCardBody } from './AnswerCardBody'
import { linkBulletSources, type AnswerCardData } from './answerCard'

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

const claims = [{ kind: 'table' as const, ref: 'crm_opportunities', verified: true }]

const renderBody = (text: string, headline: string | null, onOpen = vi.fn(), tile = true) => {
  render(
    <TooltipProvider>
      <AnswerCardBody
        card={{ ...card, headline }}
        text={text}
        chooser="Agnes"
        claims={claims}
        citations={{ onOpen }}
        anchor="m1"
        tile={tile}
      />
    </TooltipProvider>,
  )
  return onOpen
}

const HEADLINE = 'Revenue was €4.82M in Q3 2026, up 6% on Q2.'
const ANSWER = `${HEADLINE}\n\n- Retail drove the growth [source: crm_opportunities]\n- Wholesale fell [source: nowhere]`

describe('AnswerCardBody', () => {
  it('shows the answer, the number tile, the bullets and what it is based on', () => {
    renderBody(ANSWER, HEADLINE)

    const answer = screen.getByText(/Revenue was/)
    const bullet = screen.getByText(/Retail drove the growth/)
    expect(answer.compareDocumentPosition(bullet) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(within(screen.getByRole('article')).getByText('€4.82M')).toBeInTheDocument()
    const basedOn = screen.getByRole('region', { name: 'Based on' })
    expect(within(basedOn).getByText(/EU only/)).toBeInTheDocument()
    expect(within(basedOn).getByText(/without intercompany/)).toBeInTheDocument()
  })

  it('keeps what the answer is based on but drops the number tile when a view shows the figures', () => {
    renderBody(ANSWER, HEADLINE, vi.fn(), false)

    expect(screen.queryByRole('article')).not.toBeInTheDocument()
    expect(screen.getByText(/Revenue was/)).toBeInTheDocument()
    const basedOn = screen.getByRole('region', { name: 'Based on' })
    expect(within(basedOn).getByText(/EU only/)).toBeInTheDocument()
  })

  it('leaves what it is based on to the sources line in the new look', () => {
    document.documentElement.dataset.look = 'next'
    try {
      renderBody(ANSWER, HEADLINE)
      expect(within(screen.getByRole('article')).getByText('€4.82M')).toBeInTheDocument()
      expect(screen.queryByRole('region', { name: 'Based on' })).not.toBeInTheDocument()
    } finally {
      delete document.documentElement.dataset.look
    }
  })

  it('shows each change once, without repeating the arrow the chip draws', () => {
    renderBody(ANSWER, HEADLINE)
    const tile = within(screen.getByRole('article'))
    expect(tile.getByText('6% vs Q2')).toBeInTheDocument()
    expect(tile.queryByText(/↑/)).not.toBeInTheDocument()
  })

  it('opens the claim a bullet cites and drops a citation with no claim', async () => {
    const onOpen = renderBody(ANSWER, HEADLINE)

    await userEvent.click(screen.getByRole('link', { name: 'CRM opportunities' }))

    expect(onOpen).toHaveBeenCalledWith(claims[0], expect.any(String))
    expect(screen.getByText('Wholesale fell')).toBeInTheDocument()
    expect(screen.queryByText(/nowhere/)).not.toBeInTheDocument()
  })

  it.each([null, 'A sentence the answer does not start with.', 'Revenue was €4.82M'])(
    'shows the whole answer once when the headline is %s',
    (headline) => {
      renderBody(ANSWER, headline)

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

describe('linkBulletSources', () => {
  const orders = [{ kind: 'table' as const, ref: 'orders', verified: true }]

  it('cites the claim, keeps trailing notes, and leaves code fences untouched', () => {
    const linked = linkBulletSources('- Sales rose [source: orders] [estimated]', orders)
    expect(linked.cited).toEqual(orders)
    expect(linked.markdown).toMatch(/^- Sales rose .*\[estimated\]$/)
    expect(linkBulletSources('- Sales rose [source: nowhere] [estimated]', orders).markdown).toBe(
      '- Sales rose [estimated]',
    )
    const fenced = '```\n~~~\n- x [source: orders]\n```'
    expect(linkBulletSources(fenced, orders)).toEqual({ markdown: fenced, cited: [] })
  })
})
