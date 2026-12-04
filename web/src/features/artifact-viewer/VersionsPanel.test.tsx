import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { VersionRow } from './api'
import { VersionsBody, versionLink, type VersionsContext } from './VersionsPanel'

const copyText = vi.hoisted(() => vi.fn(async () => true))
vi.mock('../../patterns/useCopy', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../patterns/useCopy')>()),
  copyText,
}))

const row = (number: number): VersionRow =>
  ({ number, author_name: 'Ann', created_at: '2026-11-20T10:00:00Z' }) as unknown as VersionRow

const ctx = (over: Partial<VersionsContext> = {}): VersionsContext => ({
  api: createApiClient('test'),
  id: 'a1',
  url: 'https://artifacts.example.com/p/s1',
  manage: false,
  trashed: false,
  head: 3,
  showing: 3,
  versions: [row(1), row(2), row(3)],
  onView: vi.fn(),
  onCompare: vi.fn(),
  ...over,
})

function renderBody(c: VersionsContext) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <VersionsBody ctx={c} />
    </QueryClientProvider>,
  )
}

describe('linking to one version', () => {
  it('builds the reader link of a version', () => {
    expect(versionLink('https://artifacts.example.com/p/s1/', 2)).toBe(
      'https://artifacts.example.com/p/s1/v/2',
    )
    expect(versionLink(null, 2)).toBeNull()
  })

  it('lets a reader copy the link to an older version from the history', async () => {
    const c = ctx()
    renderBody(c)
    await userEvent.click(screen.getByRole('button', { name: 'Actions for version 2' }))
    await userEvent.click(
      await screen.findByRole('menuitem', { name: 'Copy link to this version' }),
    )
    expect(copyText).toHaveBeenCalledWith('https://artifacts.example.com/p/s1/v/2', {
      copied: 'Link to v2 copied',
    })
    expect(c.onView).not.toHaveBeenCalled()
  })

  it('offers no version link for an artifact in the trash', () => {
    renderBody(ctx({ trashed: true }))
    expect(screen.queryByRole('button', { name: /Actions for version/ })).toBeNull()
  })
})
