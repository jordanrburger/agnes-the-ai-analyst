import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { EditorApi } from './api'
import { PublishDialog, type PublishMemo } from './PublishDialog'

function mount(pageId: string | null, url: string | null = 'https://reader.test/p1') {
  const api = {
    baseVersion: vi.fn().mockResolvedValue({ summary: 'Earlier', keywords: ['one'] }),
    openComments: vi.fn().mockResolvedValue({ data: [{ id: 't1' }] }),
    publish: vi.fn().mockResolvedValue({
      artifact_id: 'a1',
      page_id: pageId,
      version: 4,
      pinned: false,
      url,
    }),
  }
  const memo = {
    current: { summary: '', keywords: '', summaryTouched: false, keywordsTouched: false },
  } as { current: PublishMemo }
  const captureCover = vi.fn().mockResolvedValue('data:image/png;base64,AAAA')
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PublishDialog
        api={api as unknown as EditorApi}
        memo={memo}
        target={{
          id: 'wc1',
          artifactId: 'a1',
          pageId,
          baseVersion: 3,
          revision: 5,
          publishedRevision: null,
        }}
        onPublished={vi.fn()}
        onKeepEditing={vi.fn()}
        onBehind={vi.fn()}
        onClose={vi.fn()}
        captureCover={captureCover}
      />
    </QueryClientProvider>,
  )
  return { api, captureCover }
}

describe('the publish dialog', () => {
  it('for a page has no summary, keywords or cover, and never reads the home comments', async () => {
    const { api, captureCover } = mount('p1')
    expect(screen.queryByLabelText(/What changed/)).toBeNull()
    expect(screen.queryByLabelText(/Keywords/)).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await screen.findByText('Version 4 of this page is live.')
    expect(api.publish).toHaveBeenCalledWith('wc1', { revision: 5 })
    expect(api.baseVersion).not.toHaveBeenCalled()
    expect(api.openComments).not.toHaveBeenCalled()
    expect(captureCover).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Open the page' })).toBeTruthy()
  })

  it('offers Details, not Open, after a page publish when there is no reader URL', async () => {
    mount('p1', null)
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await screen.findByText('Version 4 of this page is live.')
    expect(screen.getByRole('button', { name: 'Details' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Open the page' })).toBeNull()
  })

  it('for the home page keeps the summary, keywords and open comments', async () => {
    const { api } = mount(null)
    await screen.findByLabelText(/What changed/)
    expect(screen.getByLabelText(/Keywords/)).toBeTruthy()
    await waitFor(() => expect(api.openComments).toHaveBeenCalledWith('a1'))
    await waitFor(() => expect(api.baseVersion).toHaveBeenCalledWith('a1', 3))
  })
})
