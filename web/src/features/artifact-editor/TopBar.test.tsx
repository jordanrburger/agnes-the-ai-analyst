import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ComponentProps } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { TopBar } from './TopBar'

function bar(extra: Partial<ComponentProps<typeof TopBar>> = {}) {
  const props: ComponentProps<typeof TopBar> = {
    title: 'Q3 revenue review',
    onTitle: vi.fn(),
    status: { state: 'saved' },
    mode: 'document',
    onMode: vi.fn(),
    busy: false,
    panels: [],
    backLabel: 'Back to the artifact',
    editingVersion: 3,
    publishedAs: null,
    onBack: vi.fn(),
    onPreview: vi.fn(),
    onPublish: vi.fn(),
    onDownload: vi.fn(),
    onDiscard: vi.fn(),
    localBackup: true,
    ...extra,
  }
  render(<TopBar {...props} />)
  return props
}

describe('editor TopBar', () => {
  it('reads like the viewer bar: Back, the title, the version being edited and Publish', async () => {
    const user = userEvent.setup()
    const props = bar()
    expect(screen.getByRole('heading', { name: 'Q3 revenue review' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Editing v3')
    expect(screen.getByRole('status')).toHaveTextContent('Saved privately')
    await user.click(screen.getByRole('button', { name: 'Back to the artifact' }))
    expect(props.onBack).toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Publish' }))
    expect(props.onPublish).toHaveBeenCalled()
  })

  it('says what is published once nothing is left to publish', () => {
    bar({ editingVersion: null, publishedAs: 4 })
    expect(screen.getByRole('status')).toHaveTextContent('Published as v4')
    expect(screen.queryByText(/^Editing v/)).not.toBeInTheDocument()
  })

  it('gives Comments and Agnes a toggle each, pressed only for the view that shows', async () => {
    const user = userEvent.setup()
    const comments = vi.fn()
    const agnes = vi.fn()
    bar({
      panels: [
        { kind: 'comments', open: false, count: 5, onToggle: comments },
        { kind: 'assistant', open: true, onToggle: agnes },
      ],
    })
    const commentsButton = screen.getByRole('button', { name: 'Comments, 5 open' })
    const agnesButton = screen.getByRole('button', { name: 'Agnes' })
    expect(commentsButton).toHaveAttribute('aria-pressed', 'false')
    expect(agnesButton).toHaveAttribute('aria-pressed', 'true')
    await user.click(commentsButton)
    expect(comments).toHaveBeenCalled()
    await user.click(agnesButton)
    expect(agnes).toHaveBeenCalled()
  })

  it('shows the title as a menu and edits it only after Rename', async () => {
    const user = userEvent.setup()
    bar()
    expect(screen.queryByRole('textbox', { name: 'Title' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /document actions$/i }))
    await user.click(await screen.findByRole('menuitem', { name: 'Rename' }))
    expect(await screen.findByRole('textbox', { name: 'Title' })).toHaveFocus()
  })

  it('reaches Share and Settings from the title menu while editing', async () => {
    const user = userEvent.setup()
    const onShare = vi.fn()
    const onSettings = vi.fn()
    bar({ onShare, onSettings })
    await user.click(screen.getByRole('button', { name: /document actions$/i }))
    await user.click(await screen.findByRole('menuitem', { name: 'Share…' }))
    expect(onShare).toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: /document actions$/i }))
    await user.click(await screen.findByRole('menuitem', { name: 'Settings…' }))
    expect(onSettings).toHaveBeenCalled()
  })

  it('leaves Share and Settings out before the document exists', async () => {
    const user = userEvent.setup()
    bar()
    await user.click(screen.getByRole('button', { name: /document actions$/i }))
    await screen.findByRole('menuitem', { name: 'Rename' })
    expect(screen.queryByRole('menuitem', { name: 'Share…' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Settings…' })).not.toBeInTheDocument()
  })

  it('opens on the title field when the document has no title yet', () => {
    bar({ title: '' })
    expect(screen.getByRole('textbox', { name: 'Title' })).toBeInTheDocument()
  })

  it('keeps Preview, the slides switch, Download and Discard in the title menu', async () => {
    const user = userEvent.setup()
    const props = bar()
    expect(screen.queryByRole('button', { name: 'Discard' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Preview' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /document actions$/i }))
    const items = (await screen.findAllByRole('menuitem')).map((item) => item.textContent)
    expect(items).toEqual([
      'Rename',
      'Preview',
      'Show as slides',
      'Download as Markdown',
      'Discard unpublished changes…',
    ])
    await user.click(screen.getByRole('menuitem', { name: 'Discard unpublished changes…' }))
    expect(props.onDiscard).toHaveBeenCalled()
  })

  it('switches to slides from the title menu', async () => {
    const user = userEvent.setup()
    const props = bar()
    await user.click(screen.getByRole('button', { name: /document actions$/i }))
    await user.click(await screen.findByRole('menuitem', { name: 'Show as slides' }))
    expect(props.onMode).toHaveBeenCalledWith('slides')
  })

  it('offers Undo and Redo, each saying why it is off', async () => {
    const user = userEvent.setup()
    const onUndo = vi.fn()
    bar({ history: { canUndo: true, canRedo: false, onUndo, onRedo: vi.fn() } })
    await user.click(screen.getByRole('button', { name: 'Undo' }))
    expect(onUndo).toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Redo' })).toHaveAttribute('aria-disabled', 'true')
  })
})
