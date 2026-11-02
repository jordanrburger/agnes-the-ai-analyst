import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { EditorApi, PageItem } from './api'
import { PageNavigator } from './PageNavigator'
import type { SwitchResult } from './pages'

vi.mock('@tanstack/react-router', () => ({
  useRouteContext: () => ({
    bootstrap: { artifacts: { edit_prompt: 'Edit "{title}" ({url})' } },
  }),
  useRouter: () => ({ options: {}, history: { push: vi.fn() } }),
}))

const pages: PageItem[] = [
  {
    id: 'p1',
    artifact_id: 'a1',
    title: 'Pricing',
    position: 0,
    source_type: 'markdown',
    head_version: 2,
  },
  {
    id: 'p2',
    artifact_id: 'a1',
    title: 'Designed',
    position: 1,
    source_type: 'html',
    head_version: 1,
  },
]

function mount(
  overrides: {
    createPage?: ReturnType<typeof vi.fn>
    onOpen?: (pageId: string | null) => Promise<SwitchResult>
    drafts?: ReadonlySet<string>
  } = {},
) {
  const createPage =
    overrides.createPage ?? vi.fn().mockResolvedValue({ id: 'p9', title: 'Roadmap' })
  const onOpen =
    overrides.onOpen ??
    vi.fn().mockResolvedValue({ ok: true, workingCopyId: 'wc9' } as SwitchResult)
  render(
    <PageNavigator
      api={{ createPage } as unknown as EditorApi}
      artifactId="a1"
      currentPageId={null}
      pages={pages}
      drafts={overrides.drafts ?? new Set(['home'])}
      locked={false}
      busy={false}
      onOpen={onOpen}
    />,
  )
  return { createPage, onOpen }
}

async function fillAndCreate(title: string) {
  await userEvent.click(screen.getByRole('button', { name: 'New page' }))
  await userEvent.type(screen.getByLabelText('Title'), title)
  await userEvent.click(screen.getByRole('button', { name: 'Create and publish page' }))
}

describe('the page navigator', () => {
  it('lists the home page and the live pages, marks drafts and sets HTML pages aside', () => {
    mount({ drafts: new Set(['home', 'p1']) })
    expect(screen.getByText('Home page')).toBeTruthy()
    expect(screen.getByText('Pricing')).toBeTruthy()
    expect(screen.getByText('Draft', { selector: '.list-row__sub' })).toBeTruthy()
    expect(screen.getByText('HTML page, edited with Agnes')).toBeTruthy()
  })

  it('says the page is visible to readers right away before it is created', async () => {
    mount()
    await userEvent.click(screen.getByRole('button', { name: 'New page' }))
    expect(screen.getByRole('dialog').textContent).toContain('readers see it right away')
    expect(screen.getByRole('button', { name: 'Create and publish page' })).toBeTruthy()
  })

  it('creates the page once, then opens its draft', async () => {
    const { createPage, onOpen } = mount()
    await fillAndCreate('Roadmap')
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('p9'))
    expect(createPage).toHaveBeenCalledWith('a1', { title: 'Roadmap', markdown: '# Roadmap\n' })
    expect(createPage).toHaveBeenCalledTimes(1)
  })

  it('keeps the created page and only reopens its draft when opening fails', async () => {
    const onOpen = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, message: 'Draft limit reached.', handoff: null })
      .mockResolvedValueOnce({ ok: true, workingCopyId: 'wc9' })
    const { createPage } = mount({ onOpen })
    await fillAndCreate('Roadmap')
    await screen.findByText(/was created and published/)
    await userEvent.click(screen.getByRole('button', { name: 'Open it again' }))
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(2))
    expect(onOpen).toHaveBeenLastCalledWith('p9')
    expect(createPage).toHaveBeenCalledTimes(1)
  })

  it('does not retry the creation on its own when it fails', async () => {
    const createPage = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'))
    const { onOpen } = mount({ createPage })
    await fillAndCreate('Roadmap')
    await screen.findByText(/check the page list/)
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(createPage).toHaveBeenCalledTimes(1)
    expect(onOpen).not.toHaveBeenCalled()
  })
})
