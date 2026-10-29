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
  it('turns a not-shared refusal into a request for the admin', () => {
    render(
      <ErrorPage
        error={{
          ...base,
          reason: { kind: 'not_shared', object_kind: 'memory domain', name: 'Pricing' },
        }}
      />,
    )
    expect(screen.getByText('Not shared with you yet')).toBeTruthy()
    expect(screen.getByText(/The memory domain/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Copy request for your admin' })).toBeTruthy()
    expect(screen.queryByText('Ask an admin.')).toBeNull()
  })

  it('quotes the reference only on a server fault', () => {
    const { rerender } = render(<ErrorPage error={{ ...base, code: 500, tone: 'broken' }} />)
    expect(screen.getByText('Reference req-1 · 500')).toBeTruthy()
    rerender(<ErrorPage error={base} />)
    expect(screen.queryByText(/Reference/)).toBeNull()
    expect(screen.getByRole('link', { name: 'Go home' })).toHaveAttribute('href', '/')
  })
})
