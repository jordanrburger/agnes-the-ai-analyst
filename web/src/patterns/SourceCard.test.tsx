import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SourceCard } from './SourceCard'

const pipeline = [
  { label: 'Tables', value: '12 registered' },
  { label: 'Sync', value: '2 failing' },
]

describe('SourceCard', () => {
  it('names the source as a link and shows its pipeline and problem status', () => {
    render(
      <SourceCard
        name="Sales warehouse"
        href="/admin/data-sources/kbc-1"
        kind="Keboola"
        status={{ tone: 'failed', label: '2 failing syncs' }}
        pipeline={pipeline}
      />,
    )
    const card = screen.getByRole('article', { name: 'Sales warehouse' })
    expect(within(card).getByRole('link', { name: 'Sales warehouse' })).toHaveAttribute(
      'href',
      '/admin/data-sources/kbc-1',
    )
    expect(within(card).getByText('2 failing syncs')).toBeInTheDocument()
    expect(within(card).getByLabelText('Sales warehouse pipeline')).toBeInTheDocument()
  })

  it('stays quiet when the source is healthy', () => {
    render(
      <SourceCard
        name="Sales warehouse"
        href="/x"
        kind="Keboola"
        status={{ tone: 'ready', label: 'Healthy' }}
        pipeline={pipeline}
      />,
    )
    expect(screen.queryByText('Healthy')).not.toBeInTheDocument()
  })

  it('offers the next step with its action and verify link', () => {
    render(
      <SourceCard
        name="Sales warehouse"
        href="/x"
        kind="Keboola"
        status={{ tone: 'needs-you', label: 'Reaches nobody' }}
        pipeline={pipeline}
        next={{
          text: '12 tables reach nobody yet.',
          cta: 'Bundle into a data package',
          href: '/admin/packages/new',
          verify: { label: 'Preview a Library', href: '/admin/access?lens=simulate' },
        }}
      />,
    )
    expect(screen.getByRole('link', { name: 'Bundle into a data package' })).toHaveAttribute(
      'href',
      '/admin/packages/new',
    )
    expect(screen.getByRole('link', { name: 'Preview a Library' })).toBeInTheDocument()
  })
})
