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

const chatApi = {
  assistChat: vi.fn(async () => ({ generation: 0, turns: [] as unknown[] })),
  clearAssistChat: vi.fn(async () => ({ generation: 1 })),
}

function mount(
  editor: Editor,
  assist: ReturnType<typeof vi.fn>,
  assistSummary: ReturnType<typeof vi.fn> = vi.fn(),
) {
  const ctx = {
    editor,
    workingCopyId: 'wc',
    getGeneration: () => 0,
    getReadiness: () => 'ready',
    getRevision: () => 1,
    applyRange: (change: RangeChange) => applyRange(editor, change, editorExtensions),
    api: {
      assist,
      assistMessage: assist,
      assistSummary,
      assistOutcome: vi.fn(async () => undefined),
      ...chatApi,
    },
  } as unknown as EditorSlotContext
  return render(<AssistantPanel context={ctx} configured />)
}

afterEach(() => {
  while (made.length) made.pop()?.destroy()
  chatApi.assistChat.mockClear()
  chatApi.clearAssistChat.mockClear()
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
    expect(screen.getByText(/^on the whole document/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Shorten' })).not.toBeInTheDocument()
    select(editor, 'quick brown fox')
    expect(screen.getByText(/quick brown fox.*3 words/)).toBeInTheDocument()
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
    expect(screen.getByRole('textbox', BOX)).toHaveValue('')
    await userEvent.type(screen.getByRole('textbox', BOX), 'next')
    expect(screen.getByRole('textbox', BOX)).toHaveValue('next')
    expect(screen.getByRole('button', { name: 'Working' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel waiting' })).toBeInTheDocument()
  })

  it('keeps both questions and both replies after a reply-only follow-up', async () => {
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    select(editor, 'quick brown fox jumps')
    await proposal(assist)
    assist.mockResolvedValueOnce(answer('Because it is shorter.', null))
    await userEvent.type(screen.getByRole('textbox', FOLLOW), 'why is it shorter?{Enter}')
    const log = within(screen.getByRole('log'))
    await log.findByText('Because it is shorter.')
    expect(log.getByText('Here is a rewrite.')).toBeInTheDocument()
    expect(log.getByText('why is it shorter?')).toBeInTheDocument()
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
    const log = within(screen.getByRole('log'))
    await log.findByText('make it rhyme')
    expect(log.getByText('Here is a rewrite.')).toBeInTheDocument()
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
    const log = screen.getByRole('log')
    const previous = within(log).getByText('swift fox leaps')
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
    const log = within(screen.getByRole('log'))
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
    const log = within(screen.getByRole('log'))
    const accept = screen.queryByRole('button', { name: 'Accept' })
    const text = log.queryByText('swift fox leaps')
    expect(Boolean(accept)).toBe(Boolean(text))
  })

  it('keeps the proposal text beside Accept when the selection moves during a follow-up', async () => {
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    select(editor, 'quick brown fox jumps')
    await proposal(assist)
    let resolve!: (value: ReturnType<typeof answer>) => void
    assist.mockReturnValueOnce(
      new Promise((res) => {
        resolve = res
      }),
    )
    await userEvent.type(screen.getByRole('textbox', FOLLOW), 'shorter please{Enter}')
    select(editor, 'lazy dog')
    resolve(answer('Shorter.', 'swifter fox'))
    const log = within(screen.getByRole('log'))
    expect(await log.findByText('swifter fox')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Accept' })).toBeInTheDocument()
  })

  it('names the open summary, not the selection, as what a message acts on', async () => {
    const editor = open()
    const assistSummary = vi.fn().mockResolvedValueOnce({
      turn_id: 's1',
      reply: 'Here is a summary.',
      summary: 'A short summary.',
      base_revision: 1,
      charged: 'settled',
    })
    mount(editor, vi.fn(), assistSummary)
    await userEvent.click(screen.getByRole('button', { name: 'Add a summary at the top' }))
    await screen.findByRole('button', { name: 'Accept' })
    select(editor, 'quick brown fox')
    expect(screen.getByText(/on the proposed summary/i)).toBeInTheDocument()
    expect(screen.queryByText(/quick brown fox/)).not.toBeInTheDocument()
  })

  it('shows the summary card with its bold and italic as elements', async () => {
    const editor = open()
    const assistSummary = vi.fn().mockResolvedValueOnce({
      turn_id: 's1',
      reply: 'Here is a summary.',
      summary: 'About **the steam engine** and *its* fuel.',
      base_revision: 1,
      charged: 'settled',
    })
    mount(editor, vi.fn(), assistSummary)
    await userEvent.click(screen.getByRole('button', { name: 'Add a summary at the top' }))
    const bold = await screen.findByText('the steam engine')
    expect(bold.tagName).toBe('STRONG')
    expect(screen.getByText('its').tagName).toBe('EM')
    expect(screen.queryByText(/\*/)).not.toBeInTheDocument()
  })

  it('keeps markup in a summary as literal text', async () => {
    const editor = open()
    const assistSummary = vi.fn().mockResolvedValueOnce({
      turn_id: 's2',
      reply: 'Here is a summary.',
      summary: 'About <b>x</b> only.',
      base_revision: 1,
      charged: 'settled',
    })
    mount(editor, vi.fn(), assistSummary)
    await userEvent.click(screen.getByRole('button', { name: 'Add a summary at the top' }))
    expect(await screen.findByText('About <b>x</b> only.')).toBeInTheDocument()
  })

  it('shows a stored open proposal as history that cannot be accepted, with Ask again', async () => {
    chatApi.assistChat.mockResolvedValueOnce({
      generation: 2,
      turns: [
        {
          turn_id: 'old1',
          kind: 'rewrite',
          asked: 'Shorten',
          answered: 'Here is a shorter one.',
          proposal: 'a short old text',
          outcome: 'open',
          created_at: '2026-10-27T10:00:00+00:00',
        },
        {
          turn_id: 'old2',
          kind: 'insert',
          asked: 'add an intro',
          answered: 'Added.',
          proposal: 'An intro.',
          outcome: 'accepted',
          created_at: '2026-10-27T10:01:00+00:00',
        },
      ],
    })
    mount(open(), vi.fn())
    const log = within(screen.getByRole('log'))
    expect(await log.findByText('a short old text')).toBeInTheDocument()
    expect(log.queryByText('Accepted')).not.toBeInTheDocument()
    expect(log.getByText(/not applied/i)).toBeInTheDocument()
    const again = log.getAllByRole('button', { name: 'Ask again' })
    expect(again).toHaveLength(1)
    await userEvent.click(again[0] as HTMLElement)
    expect(screen.getByRole('textbox', BOX)).toHaveValue('Shorten')
    expect(screen.getByText(/Edit the request if needed and send it/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Accept' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
  })

  it('starts a new conversation only after confirmation and then empties the panel', async () => {
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    select(editor, 'quick brown fox jumps')
    await proposal(assist)
    await userEvent.click(screen.getByRole('button', { name: 'New conversation' }))
    expect(chatApi.clearAssistChat).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByRole('button', { name: 'Accept' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'New conversation' }))
    await userEvent.click(screen.getByRole('button', { name: 'Start a new conversation' }))
    await vi.waitFor(() => expect(chatApi.clearAssistChat).toHaveBeenCalledWith('wc'))
    await vi.waitFor(() => expect(screen.queryByTestId('assistant-turn')).not.toBeInTheDocument())
    expect(screen.queryByRole('button', { name: 'New conversation' })).not.toBeInTheDocument()
  })

  it('keeps the earlier question visible after dismissing a reply', async () => {
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    select(editor, 'quick brown fox jumps')
    assist.mockResolvedValueOnce(answer('It is fine as it is.', null))
    await userEvent.click(screen.getByRole('button', { name: 'Rewrite' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Dismiss' }))
    const log = within(screen.getByRole('log'))
    expect(log.getByText('It is fine as it is.')).toBeInTheDocument()
    expect(log.getByText('Rewrite')).toBeInTheDocument()
  })

  it('says when the conversation is loading and offers a retry when it cannot be loaded', async () => {
    chatApi.assistChat.mockRejectedValueOnce(new Error('offline'))
    mount(open(), vi.fn())
    expect(await screen.findByText('Could not load the conversation.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await vi.waitFor(() =>
      expect(screen.queryByText('Could not load the conversation.')).not.toBeInTheDocument(),
    )
    expect(chatApi.assistChat).toHaveBeenCalledTimes(2)
  })

  it('shows Dismissed and Replaced labels but nothing for an accepted turn', async () => {
    const turn = (id: string, outcome: string) => ({
      turn_id: id,
      kind: 'rewrite',
      asked: `ask ${id}`,
      answered: `answer ${id}`,
      proposal: `text ${id}`,
      outcome,
      created_at: '2026-10-27T10:00:00+00:00',
    })
    chatApi.assistChat.mockResolvedValueOnce({
      generation: 1,
      turns: [turn('a', 'accepted'), turn('b', 'dismissed'), turn('c', 'superseded')],
    })
    mount(open(), vi.fn())
    const log = within(screen.getByRole('log'))
    expect(await log.findByText('Dismissed')).toBeInTheDocument()
    expect(log.getByText('Replaced by a newer proposal')).toBeInTheDocument()
    expect(log.queryByText('Accepted')).not.toBeInTheDocument()
  })

  it('keeps the confirmation open and busy while the conversation is being cleared', async () => {
    let release!: (value: { generation: number }) => void
    chatApi.clearAssistChat.mockReturnValueOnce(
      new Promise((resolve) => {
        release = resolve
      }),
    )
    const editor = open()
    const assist = vi.fn()
    mount(editor, assist)
    select(editor, 'quick brown fox jumps')
    await proposal(assist)
    await userEvent.click(screen.getByRole('button', { name: 'New conversation' }))
    await userEvent.click(screen.getByRole('button', { name: 'Start a new conversation' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await userEvent.keyboard('{Escape}')
    expect(screen.getByRole('button', { name: 'Starting' })).toBeInTheDocument()
    release({ generation: 1 })
    await vi.waitFor(() => expect(screen.queryByRole('button', { name: 'Starting' })).toBeNull())
  })

  it('offers no Ask again on a stored slides or summary turn', async () => {
    const turn = (id: string, kind: string) => ({
      turn_id: id,
      kind,
      asked: `ask ${id}`,
      answered: `answer ${id}`,
      proposal: `text ${id}`,
      outcome: 'open',
      created_at: '2026-10-27T10:00:00+00:00',
    })
    chatApi.assistChat.mockResolvedValueOnce({
      generation: 1,
      turns: [turn('a', 'slides'), turn('b', 'summary'), turn('c', 'insert')],
    })
    mount(open(), vi.fn())
    const log = within(screen.getByRole('log'))
    await log.findByText('text c')
    expect(log.getAllByText(/Not applied/)).toHaveLength(3)
    expect(log.getAllByRole('button', { name: 'Ask again' })).toHaveLength(1)
  })
})
