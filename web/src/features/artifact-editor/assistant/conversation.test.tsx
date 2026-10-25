import { Editor } from '@tiptap/core'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { serializeBody } from '../document'
import { editorExtensions } from '../extensions'
import type { EditorSlotContext } from '../slots'
import { applyRange, type RangeChange } from '../transaction'
import { readSelection } from './selection'
import {
  fitHistory,
  MAX_HISTORY_CHARS,
  MAX_HISTORY_TURNS,
  storeFor,
  type HistoryTurn,
} from './store'

const made: Editor[] = []

const DOCUMENT = '# Plan\n\nThe quick brown fox jumps over the lazy dog. Then it rests.\n'

function open(markdown: string): Editor {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: markdown,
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
  editor.commands.setTextSelection(found)
}

interface Reply {
  markdown: string | null
  reply?: string
}

function turnOf(n: number, spec: Reply) {
  return {
    turn_id: `t${n}`,
    reply: spec.reply ?? `reply ${n}`,
    operation:
      spec.markdown === null ? null : { kind: 'replace' as const, markdown: spec.markdown },
    base_revision: 1,
    charged: 'settled' as const,
    comment: null,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function harness(editor: Editor) {
  const state = { revision: 1, generation: 0, calls: 0 }
  const assist = vi.fn()
  const outcome = vi.fn(async () => undefined)
  const ctx = {
    editor,
    workingCopyId: 'wc',
    getGeneration: () => state.generation,
    getReadiness: () => 'ready',
    getRevision: () => state.revision,
    applyRange: (change: RangeChange) => applyRange(editor, change, editorExtensions),
    api: { assist, assistOutcome: outcome },
  } as unknown as EditorSlotContext
  const answer = (spec: Reply) => {
    state.calls += 1
    assist.mockResolvedValueOnce(turnOf(state.calls, spec))
  }
  return { ctx, state, assist, outcome, answer, store: storeFor(editor) }
}

function bodyOf(assist: ReturnType<typeof vi.fn>, call: number) {
  return assist.mock.calls[call]?.[1] as {
    action?: string
    message?: string
    history?: HistoryTurn[]
    selection: { markdown: string; context: string }
    base_revision: number
  }
}

afterEach(() => {
  while (made.length) made.pop()?.destroy()
})

async function firstProposal(
  h: ReturnType<typeof harness>,
  editor: Editor,
  markdown = 'swift fox leaps',
) {
  select(editor, 'quick brown fox jumps')
  h.answer({ markdown })
  h.store.send(h.ctx, { action: 'rewrite' })
  await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
}

describe('a conversation on one selection', () => {
  it('keeps the previous proposal acceptable when a follow-up fails', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    h.assist.mockRejectedValueOnce(new Error('network down'))
    h.store.followUp(h.ctx, { action: 'shorten' })
    await vi.waitFor(() => expect(h.store.get().failure).not.toBeNull())
    const state = h.store.get()
    expect(state.phase).toBe('proposal')
    expect(state.proposal).toBe('swift fox leaps')
    expect(state.canApply).toBe(true)
    h.store.accept(h.ctx)
    expect(serializeBody(editor)).toContain('swift fox leaps')
  })

  it('keeps the previous proposal when the person cancels the wait, and ignores the late answer', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    const late = deferred<ReturnType<typeof turnOf>>()
    h.assist.mockReturnValueOnce(late.promise)
    h.store.followUp(h.ctx, { action: 'formal' })
    expect(h.store.get().phase).toBe('pending')
    expect(h.store.get().proposal).toBe('swift fox leaps')
    h.store.cancel(editor)
    expect(h.store.get().phase).toBe('proposal')
    expect(h.store.get().canApply).toBe(true)
    late.resolve(turnOf(9, { markdown: 'a very late text' }))
    await Promise.resolve()
    await Promise.resolve()
    expect(h.store.get().proposal).toBe('swift fox leaps')
    h.store.accept(h.ctx)
    expect(serializeBody(editor)).toContain('swift fox leaps')
  })

  it('keeps the previous proposal when the follow-up only returns a reply', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    h.answer({ markdown: null, reply: 'It already reads well.' })
    h.store.followUp(h.ctx, { message: 'Is it fine?' })
    await vi.waitFor(() => expect(h.store.get().answer).toBe('It already reads well.'))
    const state = h.store.get()
    expect(state.phase).toBe('proposal')
    expect(state.proposal).toBe('swift fox leaps')
    expect(state.canApply).toBe(true)
  })

  it('sends the original selection, the revision and the history with the latest proposal', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor, 'swift fox leaps')
    h.answer({ markdown: 'fox leaps' })
    h.store.followUp(h.ctx, { action: 'shorten' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('fox leaps'))
    h.answer({ markdown: 'The fox leaps.' })
    h.store.followUp(h.ctx, { action: 'formal' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('The fox leaps.'))

    const first = bodyOf(h.assist, 0)
    expect(first.history).toBeUndefined()
    const third = bodyOf(h.assist, 2)
    expect(third.action).toBe('formal')
    expect(third.selection.markdown).toBe(first.selection.markdown)
    expect(third.selection.markdown).toContain('quick brown fox jumps')
    expect(third.base_revision).toBe(1)
    expect(third.history).toEqual([
      { instruction: 'Rewrite', reply: 'reply 1', proposal_markdown: 'swift fox leaps' },
      { instruction: 'Shorten', reply: 'reply 2', proposal_markdown: 'fox leaps' },
    ])
  })

  it('shows the latest proposal in the preview, not the first one', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor, 'FIRST words')
    expect(editor.view.dom.textContent).toContain('FIRST words')
    h.answer({ markdown: 'SECOND words' })
    h.store.followUp(h.ctx, { action: 'shorten' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('SECOND words'))
    expect(editor.view.dom.textContent).toContain('SECOND words')
    expect(editor.view.dom.textContent).not.toContain('FIRST words')
  })

  it('records a reply-only exchange in the history with the proposal still on screen', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor, 'swift fox leaps')
    h.answer({ markdown: null, reply: 'Should I remove technical terms?' })
    h.store.followUp(h.ctx, { message: 'Is it fine?' })
    await vi.waitFor(() => expect(h.store.get().answer).not.toBeNull())
    h.answer({ markdown: 'fox leaps' })
    h.store.followUp(h.ctx, { message: 'Yes' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('fox leaps'))
    expect(bodyOf(h.assist, 2).history).toEqual([
      { instruction: 'Rewrite', reply: 'reply 1', proposal_markdown: 'swift fox leaps' },
      {
        instruction: 'Is it fine?',
        reply: 'Should I remove technical terms?',
        proposal_markdown: 'swift fox leaps',
      },
    ])
  })

  it('refuses a second request while one is waiting', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    const slow = deferred<ReturnType<typeof turnOf>>()
    h.assist.mockReturnValueOnce(slow.promise)
    h.store.followUp(h.ctx, { action: 'shorten' })
    h.store.followUp(h.ctx, { action: 'formal' })
    h.store.send(h.ctx, { action: 'rewrite' })
    expect(h.assist).toHaveBeenCalledTimes(2)
    slow.resolve(turnOf(2, { markdown: 'fox leaps' }))
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('fox leaps'))
  })

  it('applies the latest proposal as one undo step and reports only the latest turn', async () => {
    const editor = open(DOCUMENT)
    const before = serializeBody(editor)
    const h = harness(editor)
    await firstProposal(h, editor, 'swift fox leaps')
    h.answer({ markdown: 'fox leaps' })
    h.store.followUp(h.ctx, { action: 'shorten' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('fox leaps'))

    h.store.accept(h.ctx)
    expect(h.store.get().phase).toBe('applied')
    expect(serializeBody(editor)).toContain('The fox leaps over')
    expect(h.outcome).toHaveBeenCalledTimes(1)
    expect(h.outcome).toHaveBeenCalledWith('wc', 't2', 'accepted')
    editor.commands.undo()
    expect(serializeBody(editor)).toBe(before)
    expect(h.store.canFollowUp(h.ctx)).toBe(false)
  })

  it('reports a rejection for the latest turn only', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    h.answer({ markdown: 'fox leaps' })
    h.store.followUp(h.ctx, { action: 'shorten' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('fox leaps'))
    h.store.reject(h.ctx)
    expect(h.outcome).toHaveBeenCalledTimes(1)
    expect(h.outcome).toHaveBeenCalledWith('wc', 't2', 'rejected')
  })
})

describe('when the conversation ends', () => {
  it('ends on a new selection of another range but not on focusing the composer or a caret', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    expect(h.store.canFollowUp(h.ctx)).toBe(true)

    h.store.observeSelection(editor, readSelection(editor))
    expect(h.store.canFollowUp(h.ctx)).toBe(true)

    editor.commands.setTextSelection(3)
    h.store.observeSelection(editor, readSelection(editor))
    expect(h.store.canFollowUp(h.ctx)).toBe(true)

    select(editor, 'Then it rests')
    h.store.observeSelection(editor, readSelection(editor))
    expect(h.store.canFollowUp(h.ctx)).toBe(false)
    expect(h.store.get().proposal).toBe('swift fox leaps')
  })

  it('ends on any document change', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    editor.commands.insertContentAt(editor.state.doc.content.size, '<p>late edit</p>')
    expect(h.store.canFollowUp(h.ctx)).toBe(false)
    expect(h.store.get().inThread).toBe(false)
  })

  it('ends when the revision moves without an editor update and lets the person ask again', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    h.state.revision = 2
    expect(h.store.canFollowUp(h.ctx)).toBe(false)
    expect(h.store.get().inThread).toBe(true)

    h.store.syncThread(h.ctx)
    expect(h.store.get().inThread).toBe(false)
    expect(h.store.get().proposal).toBe('swift fox leaps')

    h.answer({ markdown: 'brisk fox leaps' })
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('brisk fox leaps'))
    expect(h.store.canFollowUp(h.ctx)).toBe(true)
    expect(bodyOf(h.assist, 1).base_revision).toBe(2)
    expect(bodyOf(h.assist, 1).history).toBeUndefined()
  })

  it('ends when an unsupported range is selected explicitly but not on a caret', async () => {
    const editor = open(
      '# Plan\n\nThe quick brown fox jumps over the lazy dog.\n\n```js\nconst a = 1\n```\n',
    )
    const h = harness(editor)
    await firstProposal(h, editor)
    editor.commands.setTextSelection(3)
    h.store.observeSelection(editor, readSelection(editor))
    expect(h.store.canFollowUp(h.ctx)).toBe(true)

    select(editor, 'const a')
    const reading = readSelection(editor)
    expect(reading.ok).toBe(false)
    h.store.observeSelection(editor, reading)
    expect(h.store.canFollowUp(h.ctx)).toBe(false)
  })

  it('ignores the late answer of a thread that ended and restores the proposal when a follow-up is cut', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    const late = deferred<ReturnType<typeof turnOf>>()
    h.assist.mockReturnValueOnce(late.promise)
    h.store.followUp(h.ctx, { action: 'shorten' })
    select(editor, 'Then it rests')
    h.store.observeSelection(editor, readSelection(editor))
    expect(h.store.get().phase).toBe('proposal')
    late.resolve(turnOf(5, { markdown: 'a late answer' }))
    await Promise.resolve()
    await Promise.resolve()
    expect(h.store.get().proposal).toBe('swift fox leaps')
  })

  it('ignores the answer of a request that a newer request replaced', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    select(editor, 'quick brown fox jumps')
    const old = deferred<ReturnType<typeof turnOf>>()
    h.assist.mockReturnValueOnce(old.promise)
    h.store.send(h.ctx, { action: 'rewrite' })
    h.store.cancel(editor)
    h.answer({ markdown: 'second try' })
    h.store.send(h.ctx, { action: 'shorten' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('second try'))
    old.resolve(turnOf(8, { markdown: 'stale try' }))
    await Promise.resolve()
    await Promise.resolve()
    expect(h.store.get().proposal).toBe('second try')
  })

  it('drops the proposal when the revision moved while the follow-up was working', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    const slow = deferred<ReturnType<typeof turnOf>>()
    h.assist.mockReturnValueOnce(slow.promise)
    h.store.followUp(h.ctx, { action: 'shorten' })
    h.state.revision = 2
    slow.resolve(turnOf(2, { markdown: 'fox leaps' }))
    await vi.waitFor(() => expect(h.store.get().phase).toBe('dropped'))
    expect(h.store.get().proposal).toBeNull()
  })

  it('refuses to accept after the document was saved again', async () => {
    const editor = open(DOCUMENT)
    const before = serializeBody(editor)
    const h = harness(editor)
    await firstProposal(h, editor)
    h.state.revision = 2
    h.store.accept(h.ctx)
    expect(h.store.get().canApply).toBe(false)
    expect(serializeBody(editor)).toBe(before)
  })
})

describe('the history sent with a follow-up', () => {
  const turn = (n: number, size: number): HistoryTurn => ({
    instruction: `ask ${n}`,
    reply: `reply ${n}`,
    proposal_markdown: 'p'.repeat(size),
  })

  it('keeps everything while it fits', () => {
    const turns = [turn(1, 100), turn(2, 200)]
    expect(fitHistory(turns)).toEqual(turns)
  })

  it('drops whole oldest turns and never shortens one', () => {
    const turns = [turn(1, 5000), turn(2, 5000), turn(3, 5000), turn(4, 8000)]
    const fitted = fitHistory(turns)
    expect(fitted).toEqual([turns[3]])
    const size = (list: HistoryTurn[]) =>
      list.reduce(
        (n, t) => n + t.instruction.length + t.reply.length + t.proposal_markdown.length,
        0,
      )
    expect(size(fitted)).toBeLessThanOrEqual(MAX_HISTORY_CHARS)
  })

  it('keeps at most six turns and always the latest, even a maximal one', () => {
    const many = Array.from({ length: 9 }, (_, i) => turn(i, 10))
    const fitted = fitHistory(many)
    expect(fitted).toHaveLength(MAX_HISTORY_TURNS)
    expect(fitted[fitted.length - 1]).toBe(many[8])
    const biggest = {
      instruction: 'i'.repeat(500),
      reply: 'r'.repeat(600),
      proposal_markdown: 'p'.repeat(8000),
    }
    expect(fitHistory([turn(1, 7000), biggest])).toEqual([biggest])
  })
})
