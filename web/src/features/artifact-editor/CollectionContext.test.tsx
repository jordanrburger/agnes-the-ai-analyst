import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { CollectionItem } from './api'
import { CollectionContext, hasCollectionContext, showsIndexNote } from './CollectionContext'

vi.mock('@tanstack/react-router', () => ({
  useRouter: () => ({ options: {}, history: { push: vi.fn() } }),
}))

function item(over: Partial<CollectionItem>): CollectionItem {
  return { id: 'm1', title: 'Member', can_edit: false, ...over }
}

describe('the collection context', () => {
  it('makes each row a link and offers Edit only on members the viewer may edit', async () => {
    const onEdit = vi.fn().mockResolvedValue({ ok: true, workingCopyId: 'wc2' })
    render(
      <CollectionContext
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

  it('says some members are hidden when the list is partial', () => {
    render(
      <CollectionContext
        members={{ data: [item({})], partial: true }}
        memberships={null}
        busy={false}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.getByText('Some members are hidden from you.')).toBeTruthy()
  })

  it('links the collections the artifact belongs to', () => {
    render(
      <CollectionContext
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
    expect(hasCollectionContext({ members: null, memberships: { data: [], partial: false } })).toBe(
      false,
    )
  })
})

describe('the index note', () => {
  const base = { pageId: null, readerOn: true, isCollection: true, homeMode: 'index' }

  it('shows on the home page of an index collection when the reader is on', () => {
    expect(showsIndexNote(base)).toBe(true)
  })

  it('stays away when the reader is off, on a page, for authored homes and plain artifacts', () => {
    expect(showsIndexNote({ ...base, readerOn: false })).toBe(false)
    expect(showsIndexNote({ ...base, pageId: 'p1' })).toBe(false)
    expect(showsIndexNote({ ...base, homeMode: 'authored' })).toBe(false)
    expect(showsIndexNote({ ...base, isCollection: false })).toBe(false)
  })
})
