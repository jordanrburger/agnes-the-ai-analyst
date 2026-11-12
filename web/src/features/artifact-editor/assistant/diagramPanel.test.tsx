import { Editor } from '@tiptap/core'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { serializeBody } from '../document'
import { editorExtensions } from '../extensions'
import type { EditorSlotContext } from '../slots'
import { insertDiagram } from '../transaction'
import { AssistantPanel } from './AssistantPanel'

const made: Editor[] = []

const SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 300" width="760" height="300">' +
  '<text x="1" y="1">Kotel</text></svg>'
const FIGURE = `<figure class="agnes-diagram" data-agnes-diagram="1"><figcaption>Parní stroj</figcaption>${SVG}</figure>`

function open(): Editor {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: '# Plan\n\nThe quick brown fox jumps over the lazy dog.\n',
    contentType: 'markdown',
  })
  made.push(editor)
  return editor
}

function mount(editor: Editor, assistDiagram: ReturnType<typeof vi.fn>) {
  const ctx = {
    editor,
    workingCopyId: 'wc',
    getGeneration: () => 0,
    getReadiness: () => 'ready',
    getRevision: () => 1,
    insertDiagram: (position: number, figure: string) =>
      insertDiagram(editor, position, figure, editorExtensions),
    api: {
      assistDiagram,
      assistOutcome: vi.fn(async () => undefined),
      assistChat: vi.fn(async () => ({ generation: 0, turns: [] })),
      clearAssistChat: vi.fn(async () => ({ generation: 1 })),
    },
  } as unknown as EditorSlotContext
  return render(<AssistantPanel context={ctx} configured />)
}

afterEach(() => {
  while (made.length) made.pop()?.destroy()
})

describe('the Diagram chip in the chat', () => {
  it('stays disabled until there is a draft or a selection', async () => {
    const editor = open()
    mount(editor, vi.fn())
    const chip = screen.getByRole('button', { name: 'Diagram' })
    expect(chip).toHaveAttribute('aria-disabled', 'true')
    await userEvent.type(screen.getByRole('textbox'), 'schema')
    expect(chip).toBeEnabled()
  })

  it('shows the request, the reply and the preview as turns, then adds the diagram on Accept', async () => {
    const editor = open()
    const assistDiagram = vi.fn(async () => ({
      turn_id: 't1',
      reply: 'Drew it.',
      figure_html: FIGURE,
      base_revision: 1,
      charged: 'settled' as const,
    }))
    mount(editor, assistDiagram)
    await userEvent.type(screen.getByRole('textbox'), 'schema')
    await userEvent.click(screen.getByRole('button', { name: 'Diagram' }))
    expect(await screen.findByText('Diagram: schema')).toBeInTheDocument()
    expect(screen.getByText('Drew it.')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Parní stroj' })).toBeInTheDocument()
    expect(screen.getByText(/^on the proposed diagram/i)).toBeInTheDocument()
    expect(screen.getByTestId('assistant-proposal')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Accept' }))
    expect(serializeBody(editor)).toContain(FIGURE)
  })

  it('offers Ask again when the paragraph was deleted and keeps the preview with its buttons', async () => {
    const editor = open()
    const assistDiagram = vi.fn(async () => ({
      turn_id: 't1',
      reply: 'Drew it.',
      figure_html: FIGURE,
      base_revision: 1,
      charged: 'settled' as const,
    }))
    mount(editor, assistDiagram)
    await userEvent.type(screen.getByRole('textbox'), 'schema')
    await userEvent.click(screen.getByRole('button', { name: 'Diagram' }))
    await screen.findByRole('button', { name: 'Accept' })
    act(() => {
      const last = editor.state.doc.lastChild
      if (last) {
        editor.commands.deleteRange({
          from: editor.state.doc.content.size - last.nodeSize,
          to: editor.state.doc.content.size,
        })
      }
    })
    expect(screen.queryByRole('button', { name: 'Accept' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Ask again' })).toBeInTheDocument()
    expect(screen.getByTestId('assistant-proposal')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Ask again' }))
    expect(assistDiagram).toHaveBeenCalledTimes(2)
  })
})
