import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { SuggestedNumber } from './model'
import { ReportNumberPanel, reportExcerpt, reportQuestion } from './ReportNumberPanel'

const number: SuggestedNumber = {
  key: 'report:s1',
  label: 'Daily overdue invoices',
  value: '8,400 EUR',
  href: '/agents?open=a1&run=r1',
  at: '2026-11-19T05:00:00Z',
  stale: false,
  agentId: 'a1',
  headline: 'Acme GmbH paid 8,400 EUR.',
  before: 'No change in overdue invoices.',
  summary: 'Acme GmbH paid 8,400 EUR. 4 invoices are still late, 22,800 EUR in all.',
}

describe('a number from an agent’s report', () => {
  it('opens on Home with what the report found, the report before and a way to read it all', () => {
    render(<ReportNumberPanel number={number} agentName="Invoice lookup" onClose={() => {}} />)
    expect(screen.getByText('From Invoice lookup’s latest report')).toBeInTheDocument()
    expect(screen.getByText('Acme GmbH paid 8,400 EUR.')).toBeInTheDocument()
    expect(screen.getByText('No change in overdue invoices.')).toBeInTheDocument()
    expect(screen.getByText('4 invoices are still late, 22,800 EUR in all.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Read the full report' })).toHaveAttribute(
      'href',
      '/agents?open=a1&run=r1',
    )
  })

  it('offers asking about the report only to people who can chat, under the instance name', () => {
    const { unmount } = render(
      <ReportNumberPanel
        number={number}
        agentName="Invoice lookup"
        onClose={() => {}}
        brand="Ava"
      />,
    )
    expect(screen.getByRole('button', { name: 'Ask Ava about it' })).toBeInTheDocument()
    unmount()
    render(
      <ReportNumberPanel
        number={number}
        agentName="Invoice lookup"
        onClose={() => {}}
        canChat={false}
      />,
    )
    expect(screen.queryByRole('button', { name: /about it/ })).not.toBeInTheDocument()
  })

  it('shows nothing when no number is open', () => {
    render(<ReportNumberPanel number={null} agentName="Invoice lookup" onClose={() => {}} />)
    expect(screen.queryByText('What the report found')).not.toBeInTheDocument()
  })

  it('skips a summary that only repeats the headline and shortens a long one at a sentence', () => {
    expect(reportExcerpt('Same.', 'Same.')).toBeUndefined()
    const long = `${'A sentence that keeps going. '.repeat(40)}`
    const excerpt = reportExcerpt(long, 'Headline.')!
    expect(excerpt.length).toBeLessThanOrEqual(700)
    expect(excerpt.endsWith('.')).toBe(true)
  })

  it('asks Agnes with the report’s own words', () => {
    expect(reportQuestion(number, 'Invoice lookup')).toContain('Acme GmbH paid 8,400 EUR.')
  })
})
