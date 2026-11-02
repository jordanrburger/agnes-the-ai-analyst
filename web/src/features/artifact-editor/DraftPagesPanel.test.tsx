import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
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
    await screen.findByText(/latest changes are not saved yet/)
    expect(api.create).not.toHaveBeenCalled()
  })

  it('keeps a created page that did not open and offers to open it', async () => {
    const { onOpen } = mount({ onCreated: () => Promise.resolve(false) })
    await createPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Open it' }))
    expect(onOpen).toHaveBeenCalledWith('c9')
  })
})
