import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { EditorApi } from './api'
import { DraftPagesPanel } from './DraftPagesPanel'

function mount(over: {
  beforeCreate?: () => Promise<boolean>
  onCreated?: () => Promise<boolean>
}) {
  const api = { create: vi.fn().mockResolvedValue({ id: 'c9', title: 'Fresh' }) }
  const onOpen = vi.fn()
  render(
    <DraftPagesPanel
      api={api as unknown as EditorApi}
      rootId="root1"
      currentId="root1"
      rows={[]}
      busy={false}
      beforeCreate={over.beforeCreate ?? (() => Promise.resolve(true))}
      onCreated={over.onCreated ?? (() => Promise.resolve(true))}
      onOpen={onOpen}
    />,
  )
  return { api, onOpen }
}

async function createPage() {
  await userEvent.click(screen.getByRole('button', { name: 'New page' }))
  await userEvent.type(await screen.findByLabelText('Title'), 'Fresh')
  await userEvent.click(screen.getByRole('button', { name: 'Create page' }))
}

describe('creating a draft page', () => {
  it('does not create it while the current page cannot be saved', async () => {
    const { api } = mount({ beforeCreate: () => Promise.resolve(false) })
    await createPage()
    await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Create page' })).toBeTruthy())
    expect(api.create).not.toHaveBeenCalled()
  })

  it('keeps a created page that did not open and offers to open it', async () => {
    const { onOpen } = mount({ onCreated: () => Promise.resolve(false) })
    await createPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Open it' }))
    expect(onOpen).toHaveBeenCalledWith('c9')
  })
})

describe('creating a draft page when the answer is lost', () => {
  function mountWith(create: ReturnType<typeof vi.fn>, get: ReturnType<typeof vi.fn>) {
    const onCreated = vi.fn().mockResolvedValue(true)
    render(
      <DraftPagesPanel
        api={{ create, get } as unknown as EditorApi}
        rootId="root1"
        currentId="root1"
        rows={[]}
        busy={false}
        beforeCreate={() => Promise.resolve(true)}
        onCreated={onCreated}
        onOpen={vi.fn()}
      />,
    )
    return onCreated
  }

  it('opens the page the server already made instead of creating a second one', async () => {
    const create = vi.fn().mockRejectedValue(new TypeError('network'))
    const get = vi.fn().mockResolvedValue({ draft_pages: [{ id: 'c9', title: 'Fresh' }] })
    const onCreated = mountWith(create, get)
    await createPage()
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalledWith({ id: 'c9', title: 'Fresh' }))
    expect(create).toHaveBeenCalledTimes(1)
  })

  it('checks again before a retry and does not create twice when the page appeared late', async () => {
    const create = vi.fn().mockRejectedValue(new TypeError('network'))
    const get = vi
      .fn()
      .mockResolvedValueOnce({ draft_pages: [] })
      .mockResolvedValue({ draft_pages: [{ id: 'c9', title: 'Fresh' }] })
    const onCreated = mountWith(create, get)
    await createPage()
    await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(1))
    await userEvent.click(screen.getByRole('button', { name: 'Create page' }))
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalledWith({ id: 'c9', title: 'Fresh' }))
    expect(create).toHaveBeenCalledTimes(1)
  })
})

describe('creating a draft page while pages are turned off', () => {
  it('stops offering New page after the server says so', async () => {
    const create = vi.fn().mockRejectedValue(
      new ApiError('off', 404, [], {
        error: 'artifact_knowledge_spaces_disabled',
        message: 'off',
      }),
    )
    render(
      <DraftPagesPanel
        api={{ create, get: vi.fn() } as unknown as EditorApi}
        rootId="root1"
        currentId="root1"
        rows={[]}
        busy={false}
        beforeCreate={() => Promise.resolve(true)}
        onCreated={() => Promise.resolve(true)}
        onOpen={vi.fn()}
      />,
    )
    await createPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    const button = screen.getByRole('button', { name: 'New page' })
    expect(
      (button as HTMLButtonElement).disabled || button.getAttribute('aria-disabled') === 'true',
    ).toBe(true)
  })
})
