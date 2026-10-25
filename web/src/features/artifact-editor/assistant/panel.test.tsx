import { Editor } from '@tiptap/core'
import { act, render, screen, within } from '@testing-library/react'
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

function answer(reply: string, markdown: string | null) {
  return {
    turn_id: `t-${reply}`,
    reply,
    operation: markdown === null ? null : { kind: 'replace' as const, markdown },
    base_revision: 1,
    charged: 'settled' as const,
    comment: null,
  }
}

const BOX = { name: 'Or tell Agnes what to do' }
const FOLLOW = { name: 'Ask for a change to this proposal' }

async function proposal(assist: ReturnType<typeof vi.fn>) {
  assist.mockResolvedValueOnce(answer('Here is a rewrite.', 'swift fox leaps'))
  await userEvent.click(screen.getByRole('button', { name: 'Rewrite' }))
  await screen.findByRole('button', { name: 'Accept' })
}

describe('the assistant panel as a chat', () => {
  it('names the selected text and keeps the whole-document chips', () => {
    const editor = open()
    mount(editor, vi.fn())
    expect(screen.getByTestId('assistant-context')).toHaveTextContent('On the whole document')
    expect(screen.queryByRole('button', { name: 'Shorten' })).not.toBeInTheDocument()
    select(editor, 'quick brown fox')
    expect(screen.getByTestId('assistant-context')).toHaveTextContent(
      'On “quick brown fox” (3 words)',
    )
    expect(screen.getByRole('button', { name: 'Shorten' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Split into slides' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add a summary at the top' })).toBeInTheDocument()
  })

  it('sends on Enter, keeps Shift+Enter for a new line, and stays typeable while pending', async () => {
    const editor = open()
    const assist = vi.fn((..._args: unknown[]) => new Promise(() => undefined))
    mount(editor, assist)
    select(editor, 'quick brown fox')
    const box = screen.getByRole('textbox', BOX)
    await userEvent.type(box, 'friendlier{Shift>}{Enter}{/Shift}please')
    expect(assist).not.toHaveBeenCalled()
    await userEvent.type(box, '{Enter}')
    expect(assist).toHaveBeenCalledTimes(1)
    expect(assist.mock.calls[0]?.[1]).toMatchObject({ message: 'friendlier\nplease' })
    expect(screen.getByRole('textbox', BOX)).toBeEnabled()
    await userEvent.type(screen.getByRole('textbox', BOX), 'next')
    expect(screen.getByRole('textbox', BOX)).toHaveValue('next')
    expect(screen.getByRole('button', { name: 'Working' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel waiting' })).toBeInTheDocument()
  })

  it('keeps a draft without a selection and blocks only Send', async () => {
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    const box = screen.getByRole('textbox', BOX)
    await userEvent.type(box, 'make it friendlier{Enter}')
    expect(assist).not.toHaveBeenCalled()
    expect(box).toHaveValue('make it friendlier')
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    expect(screen.getByTestId('assistant-context')).toHaveTextContent(
      'Select text in the document to send this.',
    )
  })

  it('keeps both questions and both replies after a reply-only follow-up', async () => {
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    select(editor, 'quick brown fox jumps')
    await proposal(assist)
    assist.mockResolvedValueOnce(answer('Because it is shorter.', null))
    await userEvent.type(screen.getByRole('textbox', FOLLOW), 'why is it shorter?{Enter}')
    const log = within(screen.getByTestId('assistant-conversation'))
    await log.findByText('Because it is shorter.')
    const turns = log.getAllByTestId('assistant-turn')
    expect(within(turns[0] as HTMLElement).getByText('Rewrite')).toBeInTheDocument()
    expect(log.getByText('Here is a rewrite.')).toBeInTheDocument()
    expect(log.getByText('why is it shorter?')).toBeInTheDocument()
    expect(turns).toHaveLength(2)
    expect(log.getAllByText('swift fox leaps')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Accept' })).toBeInTheDocument()
  })

  it('shows the instruction with the error when a follow-up fails', async () => {
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    select(editor, 'quick brown fox jumps')
    await proposal(assist)
    assist.mockRejectedValueOnce(new Error('boom'))
    await userEvent.type(screen.getByRole('textbox', FOLLOW), 'make it rhyme{Enter}')
    const log = within(screen.getByTestId('assistant-conversation'))
    await log.findByText('make it rhyme')
    const turns = log.getAllByTestId('assistant-turn')
    expect(turns).toHaveLength(2)
    expect(within(turns[1] as HTMLElement).getByText('make it rhyme')).toBeInTheDocument()
    expect(turns[1]?.textContent).toMatch(/failed|reach|boom/i)
    expect(screen.getByRole('button', { name: 'Accept' })).toBeInTheDocument()
  })

  it('puts the previous proposal, the new question and the waiting state in that order', async () => {
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    select(editor, 'quick brown fox jumps')
    await proposal(assist)
    assist.mockReturnValueOnce(new Promise(() => undefined))
    await userEvent.type(screen.getByRole('textbox', FOLLOW), 'shorter please{Enter}')
    const log = screen.getByTestId('assistant-conversation')
    const previous = within(log).getByTestId('assistant-proposal')
    const question = within(log).getByText('shorter please')
    const waiting = within(log).getByRole('status')
    const follows = Node.DOCUMENT_POSITION_FOLLOWING
    expect(previous.compareDocumentPosition(question) & follows).toBeTruthy()
    expect(question.compareDocumentPosition(waiting) & follows).toBeTruthy()
  })

  it('keeps the ended conversation visible after Accept', async () => {
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    select(editor, 'quick brown fox jumps')
    await proposal(assist)
    await userEvent.click(screen.getByRole('button', { name: 'Accept' }))
    const log = within(screen.getByTestId('assistant-conversation'))
    expect(await log.findByText(/Applied/)).toBeInTheDocument()
    expect(log.getByText('Here is a rewrite.')).toBeInTheDocument()
  })

  it('keeps the proposal text beside Accept after the selection moves', async () => {
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    select(editor, 'quick brown fox jumps')
    await proposal(assist)
    select(editor, 'lazy dog')
    const log = within(screen.getByTestId('assistant-conversation'))
    const accept = screen.queryByRole('button', { name: 'Accept' })
    const text = log.queryByText('swift fox leaps')
    expect(Boolean(accept)).toBe(Boolean(text))
  })
})
