import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { SpaceItem } from './api'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import type { EditorApi } from './api'
import { SpaceContext, hasSpaceContext, showsIndexNote, useSpaceContext } from './SpaceContext'

vi.mock('@tanstack/react-router', () => ({
  useRouter: () => ({ options: {}, history: { push: vi.fn() } }),
}))

function item(over: Partial<SpaceItem>): SpaceItem {
  return { id: 'm1', title: 'Member', can_edit: false, ...over }
}

describe('the space context', () => {
  it('makes each row a link and offers Edit only on members the viewer may edit', async () => {
    const onEdit = vi.fn().mockResolvedValue({ ok: true, workingCopyId: 'wc2' })
    render(
      <SpaceContext
        members={{
          data: [
            item({ id: 'm1', title: 'Editable', can_edit: true, url: 'https://reader.test/m1' }),
            item({ id: 'm2', title: 'Read only', can_edit: false }),
          ],
          partial: false,
        }}
        memberships={null}
        busy={false}
        onEdit={onEdit}
      />,
    )
    expect(screen.getByRole('link', { name: /Editable/ }).getAttribute('href')).toBe(
      'https://reader.test/m1',
    )
    expect(screen.getByRole('link', { name: /Read only/ }).getAttribute('href')).toBe(
      '/artifacts/m2',
    )
    expect(screen.queryByRole('link', { name: 'Open' })).toBeNull()
    const edits = screen.getAllByRole('button', { name: 'Edit' })
    expect(edits).toHaveLength(1)
    await userEvent.click(edits[0]!)
    expect(onEdit).toHaveBeenCalledWith('m1')
  })

  it('says how many artifacts in the space the viewer can’t open', () => {
    render(
      <SpaceContext
        members={{ data: [item({})], partial: true, locked_count: 2 }}
        memberships={null}
        busy={false}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.getByText('2 more artifacts in this space you can’t open.')).toBeTruthy()
  })

  it('names the spaces it is in on one line, counting the locked ones', () => {
    render(
      <SpaceContext
        members={null}
        memberships={{
          data: [item({ id: 'c1', title: 'Handbook' }), item({ id: 'c2', title: 'Policies' })],
          partial: true,
          locked_count: 1,
        }}
        busy={false}
        onEdit={vi.fn()}
      />,
    )
    const line = screen.getByText(/^In/)
    expect(line.textContent).toBe('In Handbook, Policies and 1 space you can’t open')
    expect(screen.getByRole('link', { name: 'Policies' }).getAttribute('href')).toBe(
      '/artifacts/c2',
    )
  })

  it('links the spaces the artifact belongs to', () => {
    render(
      <SpaceContext
        members={null}
        memberships={{ data: [item({ id: 'c1', title: 'Handbook' })], partial: false }}
        busy={false}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.getByRole('link', { name: /Handbook/ }).getAttribute('href')).toBe(
      '/artifacts/c1',
    )
  })

  it('has nothing to show for a plain artifact', () => {
    expect(hasSpaceContext({ members: null, memberships: { data: [], partial: false } })).toBe(
      false,
    )
  })
})

describe('the index note', () => {
  const base = { pageId: null, readerOn: true, isSpace: true, homeMode: 'index' }

  it('shows on the home page of an index space when the reader is on', () => {
    expect(showsIndexNote(base)).toBe(true)
  })

  it('stays away when the reader is off, on a page, for authored homes and plain artifacts', () => {
    expect(showsIndexNote({ ...base, readerOn: false })).toBe(false)
    expect(showsIndexNote({ ...base, pageId: 'p1' })).toBe(false)
    expect(showsIndexNote({ ...base, homeMode: 'authored' })).toBe(false)
    expect(showsIndexNote({ ...base, isSpace: false })).toBe(false)
  })
})

describe('the quick filter on long lists', () => {
  const many = Array.from({ length: 8 }, (_, index) =>
    item({ id: `m${index}`, title: index === 3 ? 'Quarterly plan' : `Member ${index}` }),
  )

  it('narrows a member list over six rows by title', async () => {
    render(
      <SpaceContext
        members={{ data: many, partial: false }}
        memberships={null}
        busy={false}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.getAllByRole('link')).toHaveLength(8)
    await userEvent.type(screen.getByRole('searchbox'), 'quarterly')
    expect(screen.getAllByRole('link')).toHaveLength(1)
  })

  it('offers no filter on a short list', () => {
    render(
      <SpaceContext
        members={{ data: many.slice(0, 3), partial: false }}
        memberships={null}
        busy={false}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.queryByRole('searchbox')).toBeNull()
  })
})

describe('reading the space context with the reader off', () => {
  function wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
  }

  it('skips the index-mode read and still shows the members', async () => {
    const api = {
      spaceMembers: vi.fn().mockResolvedValue({ data: [item({})], partial: false }),
      spaces: vi.fn().mockResolvedValue({ data: [], partial: false }),
      homeMode: vi.fn().mockRejectedValue(new Error('reader disabled')),
    }
    const { result } = renderHook(
      () => useSpaceContext(api as unknown as EditorApi, 'a1', true, false),
      { wrapper },
    )
    await waitFor(() => expect(result.current.members).not.toBeNull())
    expect(api.homeMode).not.toHaveBeenCalled()
    expect(result.current.failed).toBe(false)
  })
})
