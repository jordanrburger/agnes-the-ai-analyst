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

  it('carries the request id only on a server fault', () => {
    const { container, rerender } = render(
      <ErrorPage error={{ ...base, code: 500, tone: 'broken' }} />,
    )
    expect(container.textContent).toContain('req-1')
    rerender(<ErrorPage error={base} />)
    expect(container.textContent).not.toContain('req-1')
  })

  it('tells a reader of an artifact it cannot open that a pasted link may have been cut', () => {
    const { container } = render(
      <ErrorPage
        error={{
          ...base,
          code: 404,
          tone: 'gone',
          reason: { kind: 'artifact_unavailable', share: 'Zz9NoSuchArtifact000000' },
        }}
      />,
    )
    expect(container.textContent).toContain(
      'A link copied from a chat or an editor may have lost a trailing _ or -.',
    )
    expect(screen.getByRole('link', { name: 'Request access' }).getAttribute('href')).toBe(
      '/artifacts-access?share=Zz9NoSuchArtifact000000',
    )
  })
})
