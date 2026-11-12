import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { EditorApi } from './api'
import { PublishDialog, type PublishMemo, type PublishTarget } from './PublishDialog'

function mount(
  pageId: string | null,
  url: string | null = 'https://reader.test/p1',
  extra: Partial<PublishTarget> = {},
) {
  const api = {
    get: vi.fn().mockResolvedValue({ revision: 9 }),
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
          ...extra,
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
  it('for a page offers a summary and keywords but no cover, and never reads the home comments', async () => {
    const { api, captureCover } = mount('p1')
    await screen.findByLabelText(/What changed/)
    expect(screen.getByLabelText(/Tags/)).toBeTruthy()
    await waitFor(() => expect(api.baseVersion).toHaveBeenCalledWith('a1', 3, 'p1'))
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await screen.findByText(/Version 4/)
    expect(api.publish).toHaveBeenCalledWith('wc1', { revision: 5 })
    expect(api.openComments).not.toHaveBeenCalled()
    expect(captureCover).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Open the page' })).toBeTruthy()
  })

  it('offers Details, not Open, after a page publish when there is no reader URL', async () => {
    mount('p1', null)
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await screen.findByText(/Version 4/)
    expect(screen.getByRole('button', { name: 'Details' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Open the page' })).toBeNull()
  })

  it('tells the author what the publish response notices say', async () => {
    const { api } = mount(null)
    const message = 'Embedded Google Sheets or Docs are not shown here; readers see a link instead.'
    api.publish.mockResolvedValueOnce({
      artifact_id: 'a1',
      page_id: null,
      version: 4,
      pinned: false,
      url: null,
      notices: [
        { code: 'embeds_google_hidden', message },
        { code: 'other_notice', message: 'A second thing to know.' },
      ],
    })
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await screen.findByText(/Version 4/)
    expect(screen.getByText(message)).toBeTruthy()
    expect(screen.getByText('A second thing to know.')).toBeTruthy()
  })

  it('for the home page keeps the summary, keywords and open comments', async () => {
    const { api } = mount(null)
    await screen.findByLabelText(/What changed/)
    expect(screen.getByLabelText(/Tags/)).toBeTruthy()
    await waitFor(() => expect(api.openComments).toHaveBeenCalledWith('a1'))
    await waitFor(() => expect(api.baseVersion).toHaveBeenCalledWith('a1', 3, null))
  })

  it('says readers still see the pinned version after a publish', async () => {
    const { api } = mount(null)
    api.publish.mockResolvedValueOnce({
      artifact_id: 'a1',
      page_id: null,
      version: 4,
      head_version: 2,
      pinned: true,
      url: 'https://reader.test/p1',
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Publish' }))
    expect(await screen.findByText(/Readers still see version 2/)).toBeTruthy()
  })
})

describe('the publish dialog of a document with draft pages', () => {
  it('from a draft page sends the root revision and names the initiating page', async () => {
    const { api } = mount(null, null, {
      id: 'c1',
      artifactId: null,
      baseVersion: null,
      revision: 4,
      parentId: 'root1',
      pendingPages: 2,
    })
    await screen.findByText(/its 2 pages/)
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await waitFor(() =>
      expect(api.publish).toHaveBeenCalledWith('root1', {
        revision: 9,
        initiating_page: { working_copy_id: 'c1', revision: 4 },
      }),
    )
    expect(api.get).toHaveBeenCalledWith('root1')
  })

  it('stays enabled when the home is published but pages are pending', () => {
    mount(null, null, { revision: 5, publishedRevision: 5, pendingPages: 1 })
    const button = screen.getByRole('button', { name: 'Publish' })
    expect((button as HTMLButtonElement).disabled).toBe(false)
    expect(button.getAttribute('aria-disabled')).not.toBe('true')
  })

  it('is disabled when the home is published and nothing is pending', () => {
    mount(null, null, { revision: 5, publishedRevision: 5, pendingPages: 0 })
    const button = screen.getByRole('button', { name: 'Publish' })
    expect(
      (button as HTMLButtonElement).disabled || button.getAttribute('aria-disabled') === 'true',
    ).toBe(true)
  })
})

describe('the publish dialog after a partial publish', () => {
  const partial = {
    artifact_id: 'a1',
    version: 4,
    pinned: false,
    status: 'partial',
    pages: [
      {
        working_copy_id: 'p1',
        outcome: 'failed',
        unpublished_changes: true,
        error: { code: 'invalid_content', message: 'invalid_content' },
      },
      { working_copy_id: 'p2', outcome: 'published', unpublished_changes: true },
    ],
  }

  function partialMount(retry: unknown) {
    const onOpenPage = vi.fn()
    const api = {
      get: vi.fn().mockResolvedValue({ revision: 9 }),
      publish: vi.fn().mockResolvedValueOnce(partial).mockRejectedValueOnce(retry),
    }
    render(
      <QueryClientProvider client={new QueryClient()}>
        <PublishDialog
          api={api as unknown as EditorApi}
          memo={{
            current: { summary: '', keywords: '', summaryTouched: false, keywordsTouched: false },
          }}
          target={{
            id: 'root1',
            artifactId: null,
            pageId: null,
            baseVersion: null,
            revision: 2,
            publishedRevision: null,
            pendingPages: 2,
          }}
          pageTitles={{ p1: 'First', p2: 'Second' }}
          onOpenPage={onOpenPage}
          onPublished={vi.fn()}
          onKeepEditing={vi.fn()}
          onBehind={vi.fn()}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    )
    return { api, onOpenPage }
  }

  it('lists readable reasons and the page with newer edits, each with a way to open it', async () => {
    const { onOpenPage } = partialMount(new Error('x'))
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await screen.findByRole('button', { name: 'Try the pages again' })
    const opens = screen.getAllByRole('button', { name: 'Open page' })
    expect(opens).toHaveLength(2)
    await userEvent.click(opens[0]!)
    expect(onOpenPage).toHaveBeenCalledWith('p1')
  })

  it('shows the pages_invalid list when the retry is refused', async () => {
    partialMount(
      new ApiError('invalid', 422, [], {
        error: 'pages_invalid',
        pages: [{ working_copy_id: 'p1', title: 'First', code: 'invalid_content', message: 'x' }],
      }),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Try the pages again' }))
    await waitFor(() =>
      expect(screen.getAllByRole('button', { name: 'Open page' })).toHaveLength(3),
    )
  })

  it('shows document_publishing when the retry meets contention', async () => {
    partialMount(
      new ApiError('busy', 409, [], {
        error: 'document_publishing',
        message: 'The document is being published.',
      }),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Try the pages again' }))
    await screen.findByText('The document is being published.')
  })
})

describe('the publish dialog of a draft page when the homepage moved on', () => {
  it('offers to open the homepage instead of the rebase', async () => {
    const onBehind = vi.fn()
    const onOpenPage = vi.fn()
    const api = {
      get: vi.fn().mockResolvedValue({ revision: 9 }),
      publish: vi
        .fn()
        .mockRejectedValue(new ApiError('behind', 409, [], { error: 'base_not_head' })),
    }
    render(
      <QueryClientProvider client={new QueryClient()}>
        <PublishDialog
          api={api as unknown as EditorApi}
          memo={{
            current: { summary: '', keywords: '', summaryTouched: false, keywordsTouched: false },
          }}
          target={{
            id: 'c1',
            artifactId: null,
            pageId: null,
            baseVersion: null,
            revision: 2,
            publishedRevision: null,
            parentId: 'root1',
            pendingPages: 1,
          }}
          onOpenPage={onOpenPage}
          onPublished={vi.fn()}
          onKeepEditing={vi.fn()}
          onBehind={onBehind}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Open the homepage' }))
    expect(onOpenPage).toHaveBeenCalledWith('root1')
    expect(onBehind).not.toHaveBeenCalled()
  })
})

describe('the publish dialog after a complete publish with newer page edits', () => {
  it('offers to open the page and no retry of the document publish', async () => {
    const onOpenPage = vi.fn()
    const api = {
      publish: vi.fn().mockResolvedValue({
        artifact_id: 'a1',
        version: 4,
        pinned: false,
        status: 'complete',
        pages: [{ working_copy_id: 'p2', outcome: 'published', unpublished_changes: true }],
      }),
    }
    render(
      <QueryClientProvider client={new QueryClient()}>
        <PublishDialog
          api={api as unknown as EditorApi}
          memo={{
            current: { summary: '', keywords: '', summaryTouched: false, keywordsTouched: false },
          }}
          target={{
            id: 'root1',
            artifactId: null,
            pageId: null,
            baseVersion: null,
            revision: 2,
            publishedRevision: null,
            pendingPages: 1,
          }}
          pageTitles={{ p2: 'Second' }}
          onOpenPage={onOpenPage}
          onPublished={vi.fn()}
          onKeepEditing={vi.fn()}
          onBehind={vi.fn()}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Open page' }))
    expect(onOpenPage).toHaveBeenCalledWith('p2')
    expect(screen.queryByRole('button', { name: 'Try the pages again' })).toBeNull()
  })
})
