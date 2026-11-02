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
    drafts?: ReadonlySet<string>
  } = {},
) {
  const createPage =
    overrides.createPage ?? vi.fn().mockResolvedValue({ id: 'p9', title: 'Roadmap' })
  const order: string[] = []
  const refreshPages = vi.fn(async () => {
    order.push('refresh')
  })
  const onCreated = vi.fn(async () => {
    order.push('created')
  })
  const onOpen = vi.fn().mockResolvedValue({ ok: true, workingCopyId: 'wc9' } as SwitchResult)
  render(
    <PageNavigator
      api={{ createPage } as unknown as EditorApi}
      artifactId="a1"
      currentPageId={null}
      pages={pages}
      drafts={overrides.drafts ?? new Set(['home'])}
      locked={false}
      busy={false}
      refreshPages={refreshPages}
      onOpen={onOpen}
      onCreated={onCreated}
    />,
  )
  return { createPage, onOpen, onCreated, refreshPages, order }
}

async function fillAndCreate(title: string) {
  await userEvent.click(screen.getByRole('button', { name: 'New page' }))
  await userEvent.type(screen.getByLabelText('Title'), title)
  await userEvent.click(screen.getByRole('button', { name: 'Create and publish page' }))
}

describe('the page navigator', () => {
  it('lists the home page and the live pages, marks drafts and sets HTML pages aside', () => {
    mount({ drafts: new Set(['home', 'p1']) })
    expect(screen.getByText('Pricing')).toBeTruthy()
    expect(screen.getAllByText('Draft')).toHaveLength(2)
    expect(screen.getByRole('button', { name: /Designed/ }).hasAttribute('disabled')).toBe(true)
    expect(screen.getByRole('button', { name: /Pricing/ }).hasAttribute('disabled')).toBe(false)
  })

  it('says the page is visible to readers right away before it is created', async () => {
    mount()
    await userEvent.click(screen.getByRole('button', { name: 'New page' }))
    expect(screen.getByRole('dialog').textContent).toContain('readers see it right away')
    expect(screen.getByRole('button', { name: 'Create and publish page' })).toBeTruthy()
  })

  it('creates the page once and hands the created page over at once', async () => {
    const { createPage, onCreated, refreshPages } = mount()
    await fillAndCreate('Roadmap')
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith({ id: 'p9', title: 'Roadmap' }))
    expect(createPage).toHaveBeenCalledWith('a1', { title: 'Roadmap', markdown: '# Roadmap\n' })
    expect(createPage).toHaveBeenCalledTimes(1)
    expect(refreshPages).not.toHaveBeenCalled()
  })

  it('refreshes the page list but does not retry when the connection drops', async () => {
    const createPage = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'))
    const { onCreated, refreshPages } = mount({ createPage })
    await fillAndCreate('Roadmap')
    await screen.findByText(/check the page list/)
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(createPage).toHaveBeenCalledTimes(1)
    expect(refreshPages).toHaveBeenCalledTimes(1)
    expect(onCreated).not.toHaveBeenCalled()
  })
})
