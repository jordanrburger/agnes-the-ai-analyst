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
    panel: null,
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
    expect(screen.getByText('Editing v3')).toBeInTheDocument()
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

  it('opens comments from one labelled toggle with the open count', async () => {
    const user = userEvent.setup()
    const onToggle = vi.fn()
    bar({ panel: { kind: 'comments', open: false, count: 5, onToggle } })
    await user.click(screen.getByRole('button', { name: 'Comments, 5 open' }))
    expect(onToggle).toHaveBeenCalled()
  })

  it('keeps Discard in ⋯ as the last, dangerous item', async () => {
    const user = userEvent.setup()
    const props = bar()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Discard unpublished changes…' }))
    expect(props.onDiscard).toHaveBeenCalled()
  })
})
