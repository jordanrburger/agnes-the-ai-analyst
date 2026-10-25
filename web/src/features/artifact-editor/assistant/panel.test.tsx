import { Editor } from '@tiptap/core'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { editorExtensions } from '../extensions'
import type { EditorSlotContext } from '../slots'
import { applyRange, type RangeChange } from '../transaction'
import { AssistantPanel } from './AssistantPanel'

const made: Editor[] = []

const DOCUMENT = '# Plan\n\nThe quick brown fox jumps over the lazy dog. Then it rests.\n'

function open(): Editor {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: DOCUMENT,
    contentType: 'markdown',
  })
  made.push(editor)
  return editor
}

function select(editor: Editor, needle: string) {
  let found: { from: number; to: number } | null = null
  editor.state.doc.descendants((node, pos) => {
    const at = node.isText ? (node.text ?? '').indexOf(needle) : -1
    if (at >= 0) found = { from: pos + at, to: pos + at + needle.length }
  })
  if (!found) throw new Error(`no ${needle}`)
  act(() => {
    editor.commands.setTextSelection(found as { from: number; to: number })
  })
}

function mount(editor: Editor, assist: ReturnType<typeof vi.fn>) {
  const ctx = {
    editor,
    workingCopyId: 'wc',
    getGeneration: () => 0,
    getReadiness: () => 'ready',
    getRevision: () => 1,
    applyRange: (change: RangeChange) => applyRange(editor, change, editorExtensions),
    api: { assist, assistOutcome: vi.fn(async () => undefined) },
  } as unknown as EditorSlotContext
  return render(<AssistantPanel context={ctx} configured />)
}

afterEach(() => {
  while (made.length) made.pop()?.destroy()
})

describe('the assistant panel as a chat', () => {
  it('names what the chips act on, following the selection', () => {
    const editor = open()
    mount(editor, vi.fn())
    expect(screen.getByTestId('assistant-context')).toHaveTextContent('On the whole document')
    expect(screen.getByRole('button', { name: 'Split into slides' })).toBeInTheDocument()
    select(editor, 'quick brown fox')
    expect(screen.getByTestId('assistant-context')).toHaveTextContent(
      'On the selected text (3 words)',
    )
    expect(screen.getByRole('button', { name: 'Shorten' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Split into slides' })).not.toBeInTheDocument()
  })

  it('sends on Enter, keeps Shift+Enter for a new line, and locks while pending', async () => {
    const editor = open()
    const assist = vi.fn((..._args: unknown[]) => new Promise(() => undefined))
    mount(editor, assist)
    select(editor, 'quick brown fox')
    const box = screen.getByRole('textbox', { name: 'Or tell Agnes what to do' })
    await userEvent.type(box, 'friendlier{Shift>}{Enter}{/Shift}please')
    expect(assist).not.toHaveBeenCalled()
    await userEvent.type(box, '{Enter}')
    expect(assist).toHaveBeenCalledTimes(1)
    expect(assist.mock.calls[0]?.[1]).toMatchObject({ message: 'friendlier\nplease' })
    expect(screen.getByRole('textbox', { name: 'Or tell Agnes what to do' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Working' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel waiting' })).toBeInTheDocument()
  })
})
