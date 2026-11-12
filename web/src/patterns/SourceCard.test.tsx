import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SourceCard } from './SourceCard'
import { STATUS_WORDS } from './statusWords'

const source = { name: 'Sales warehouse', href: '/admin/data-sources/kbc-1', kind: 'Keboola' }
const pipeline = [
  { label: 'Tables', value: '12 registered' },
  { label: 'Sync', value: '2 failing' },
]

describe('SourceCard', () => {
  it('links the source and shows its problem with the shared status word and its reason', () => {
    render(<SourceCard {...source} status="failed" reason="2 failing syncs" pipeline={pipeline} />)
    expect(screen.getByRole('link', { name: source.name })).toHaveAttribute('href', source.href)
    expect(screen.getByText(STATUS_WORDS.failed)).toBeInTheDocument()
    expect(screen.getByText('2 failing syncs')).toBeInTheDocument()
    expect(screen.getByLabelText(`${source.name} pipeline`)).toBeInTheDocument()
  })

  it('shows no status or reason for a healthy source', () => {
    render(<SourceCard {...source} status="ready" reason="Healthy" pipeline={pipeline} />)
    expect(screen.queryByText(STATUS_WORDS.ready)).not.toBeInTheDocument()
    expect(screen.queryByText('Healthy')).not.toBeInTheDocument()
  })

  it('offers the next step as a link with a verify link', () => {
    const next = {
      text: 'Tables reach nobody yet.',
      cta: 'Bundle into a data package',
      href: '/admin/packages/new',
      verify: { label: 'Preview a Library', href: '/admin/access?lens=simulate' },
    }
    render(<SourceCard {...source} status="needs-you" pipeline={pipeline} next={next} />)
    expect(screen.getByRole('link', { name: next.cta })).toHaveAttribute('href', next.href)
    expect(screen.getByRole('link', { name: next.verify.label })).toHaveAttribute(
      'href',
      next.verify.href,
    )
  })
})
