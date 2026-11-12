import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { EditorApi, PageItem } from './api'
import { PageNavigator } from './PageNavigator'
import { allowedParents } from './pageTree'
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
    movePage?: ReturnType<typeof vi.fn>
    drafts?: ReadonlySet<string>
    pages?: PageItem[]
    treeEnabled?: boolean
  } = {},
) {
  const createPage =
    overrides.createPage ?? vi.fn().mockResolvedValue({ id: 'p9', title: 'Roadmap' })
  const movePage = overrides.movePage ?? vi.fn().mockResolvedValue({})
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
      api={{ createPage, movePage } as unknown as EditorApi}
      artifactId="a1"
      currentPageId={null}
      pages={overrides.pages ?? pages}
      treeEnabled={overrides.treeEnabled}
      drafts={overrides.drafts ?? new Set(['home'])}
      locked={false}
      busy={false}
      refreshPages={refreshPages}
      onOpen={onOpen}
      onCreated={onCreated}
    />,
  )
  return { createPage, movePage, onOpen, onCreated, refreshPages, order }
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

  it('shows nested pages indented and moves a page when the page tree is on', async () => {
    const tree: PageItem[] = [
      ...pages.slice(0, 1),
      {
        id: 'c1',
        artifact_id: 'a1',
        title: 'Enterprise',
        position: 0,
        source_type: 'markdown',
        head_version: 1,
        parent_page_id: 'p1',
      },
    ]
    const { movePage, refreshPages } = mount({ pages: tree, treeEnabled: true })
    const indented = screen.getByText('Enterprise').closest<HTMLElement>('[style*="padding"]')
    expect(indented?.style.paddingInlineStart).toBe('16px')
    await userEvent.click(screen.getByRole('button', { name: 'Move Enterprise' }))
    await userEvent.click(screen.getByRole('button', { name: 'Move page' }))
    await waitFor(() =>
      expect(movePage).toHaveBeenCalledWith('a1', 'c1', { parent_page_id: 'p1', position: 0 }),
    )
    await waitFor(() => expect(refreshPages).toHaveBeenCalledTimes(1))
  })

  it('offers no move action while the page tree is off', () => {
    mount()
    expect(screen.queryByRole('button', { name: /^Move / })).toBeNull()
  })

  it('refreshes the page list before it shows why a move failed', async () => {
    const tree: PageItem[] = [
      ...pages.slice(0, 1),
      {
        id: 'c1',
        artifact_id: 'a1',
        title: 'Enterprise',
        position: 0,
        source_type: 'markdown',
        head_version: 1,
        parent_page_id: 'p1',
      },
    ]
    const movePage = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'))
    const { refreshPages } = mount({ pages: tree, treeEnabled: true, movePage })
    await userEvent.click(screen.getByRole('button', { name: 'Move Enterprise' }))
    await userEvent.click(screen.getByRole('button', { name: 'Move page' }))
    await waitFor(() => expect(refreshPages).toHaveBeenCalledTimes(1))
    expect(movePage).toHaveBeenCalledTimes(1)
  })
})

describe('parents that fit the depth limit', () => {
  const chain = (count: number) =>
    Array.from({ length: count }, (_, index) => ({
      id: `n${index}`,
      title: `N${index}`,
      head_version: 1,
      parent_page_id: index ? `n${index - 1}` : null,
    }))

  it('drops a parent whose subtree would pass the limit and the page own descendants', () => {
    const rows = chain(11)
    expect(allowedParents(rows, null).map((row) => row.id)).not.toContain('n10')
    expect(allowedParents(rows, null).map((row) => row.id)).toContain('n9')
    const moved = allowedParents([...rows, { id: 'x', title: 'X', head_version: 1 }], 'x')
    expect(moved.map((row) => row.id)).not.toContain('n10')
    const lone = allowedParents(chain(3), 'n1').map((row) => row.id)
    expect(lone).toEqual(['n0'])
  })
})
