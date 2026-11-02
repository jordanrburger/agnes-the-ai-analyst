import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { PaneDropTarget } from './PaneDropTarget'

function dropOn(element: HTMLElement, file: File) {
  const dataTransfer = { files: [file], types: ['Files'] }
  fireEvent.dragEnter(element, { dataTransfer })
  fireEvent.drop(element, { dataTransfer })
}

function mount(enabled: boolean, onFiles: (files: File[]) => void) {
  render(
    <PaneDropTarget enabled={enabled} onFiles={onFiles} className="pane">
      <p>Transcript</p>
      <form aria-label="Composer" onDrop={(event) => event.preventDefault()} />
    </PaneDropTarget>,
  )
}

describe('PaneDropTarget', () => {
  it('takes a file dropped anywhere on the conversation pane', async () => {
    const onFiles = vi.fn()
    mount(true, onFiles)
    const file = new File(['# Runbook'], 'runbook.md', { type: 'text/markdown' })
    dropOn(screen.getByText('Transcript'), file)
    await waitFor(() => expect(onFiles).toHaveBeenCalledWith([file]))
  })

  it('leaves a drop the composer already took to the composer', async () => {
    const onFiles = vi.fn()
    mount(true, onFiles)
    dropOn(screen.getByRole('form', { name: 'Composer' }), new File(['x'], 'x.md'))
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(onFiles).not.toHaveBeenCalled()
  })

  it('takes nothing while the pane is not the Create tab', async () => {
    const onFiles = vi.fn()
    mount(false, onFiles)
    dropOn(screen.getByText('Transcript'), new File(['x'], 'x.md'))
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(onFiles).not.toHaveBeenCalled()
  })
})
