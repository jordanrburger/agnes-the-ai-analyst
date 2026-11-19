import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { PageError } from '../../bootstrap'
import { ErrorPage } from './ErrorPage'

vi.mock('../../patterns/AppLink', () => ({
  AppLink: ({ href, children }: { href: string; children: ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}))

const base: PageError = {
  code: 403,
  title: 'You can’t open this',
  explain: 'Ask an admin.',
  tone: 'locked',
  reason: null,
  request_id: 'req-1',
  debug: null,
}

describe('ErrorPage', () => {
  it('lets a reader copy a request naming what was not shared', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })
    render(
      <ErrorPage
        error={{
          ...base,
          reason: { kind: 'not_shared', object_kind: 'memory domain', name: 'Pricing' },
        }}
      />,
    )
    const [copy] = screen.getAllByRole('button')
    copy?.click()
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('"Pricing" memory domain'))
  })

  it('offers Request access for an artifact the reader cannot open, without saying it exists', () => {
    render(
      <ErrorPage
        error={{
          ...base,
          code: 404,
          tone: 'gone',
          reason: { kind: 'artifact_unavailable', share: 'abc_123' },
        }}
      />,
    )
    expect(screen.getByRole('heading', { name: 'You can’t open this artifact' })).toBeInTheDocument()
    expect(screen.getByText(/It may be private, or it may have been deleted/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Request access' })).toHaveAttribute(
      'href',
      '/artifacts-access?share=abc_123',
    )
  })

  it('carries the request id only on a server fault', () => {
    const { container, rerender } = render(
      <ErrorPage error={{ ...base, code: 500, tone: 'broken' }} />,
    )
    expect(container.textContent).toContain('req-1')
    rerender(<ErrorPage error={base} />)
    expect(container.textContent).not.toContain('req-1')
  })
})
