import { Editor } from '@tiptap/core'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { serializeBody } from '../document'
import { editorExtensions } from '../extensions'
import type { EditorSlotContext } from '../slots'
import { applyRange, type RangeChange } from '../transaction'
import { readSelection } from './selection'
import { chatMocks } from './chatMocks'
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
    saved: true,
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

function harness(editor: Editor, extra: Record<string, unknown> = {}) {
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
    api: { assist, assistOutcome: outcome, ...chatMocks(), ...extra },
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
      {
        instruction: 'Rewrite',
        reply: 'reply 1',
        proposal_markdown: 'swift fox leaps',
        turn_id: 't1',
      },
      { instruction: 'Shorten', reply: 'reply 2', proposal_markdown: 'fox leaps', turn_id: 't2' },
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
      {
        instruction: 'Rewrite',
        reply: 'reply 1',
        proposal_markdown: 'swift fox leaps',
        turn_id: 't1',
      },
      {
        instruction: 'Is it fine?',
        reply: 'Should I remove technical terms?',
        proposal_markdown: 'swift fox leaps',
        turn_id: 't2',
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

  it('applies the latest proposal as one undo step and reports the earlier one superseded and the latest accepted', async () => {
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
    expect(h.outcome).toHaveBeenCalledTimes(2)
    expect(h.outcome).toHaveBeenCalledWith('wc', 't1', 'superseded', 0)
    expect(h.outcome).toHaveBeenCalledWith('wc', 't2', 'accepted', 0)
    editor.commands.undo()
    expect(serializeBody(editor)).toBe(before)
    expect(h.store.canFollowUp(h.ctx)).toBe(false)
  })

  it('reports the earlier proposal superseded and a rejection for the latest', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor)
    await firstProposal(h, editor)
    h.answer({ markdown: 'fox leaps' })
    h.store.followUp(h.ctx, { action: 'shorten' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('fox leaps'))
    h.store.reject(h.ctx)
    expect(h.outcome).toHaveBeenCalledTimes(2)
    expect(h.outcome).toHaveBeenCalledWith('wc', 't1', 'superseded', 0)
    expect(h.outcome).toHaveBeenCalledWith('wc', 't2', 'rejected', 0)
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
    const small = Math.floor(MAX_HISTORY_CHARS * 0.4)
    const last = Math.floor(MAX_HISTORY_CHARS * 0.7)
    const turns = [turn(1, small), turn(2, small), turn(3, small), turn(4, last)]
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
      proposal_markdown: 'p'.repeat(MAX_HISTORY_CHARS - 1100),
    }
    expect(fitHistory([turn(1, 100), biggest])).toEqual([biggest])
  })
})

const STORED = {
  turn_id: 'old1',
  kind: 'rewrite' as const,
  asked: 'Shorten',
  answered: 'Done.',
  proposal: 'an old proposal',
  outcome: 'open' as const,
  created_at: '2026-10-27T10:00:00+00:00',
}

function chatApi(generation = 3, turns: (typeof STORED)[] = [STORED]) {
  let current = generation
  let shown = turns
  return {
    assistChat: vi.fn(async () => ({ generation: current, turns: shown })),
    clearAssistChat: vi.fn(async () => {
      current += 1
      shown = []
      return { generation: current }
    }),
  }
}

async function loaded(h: ReturnType<typeof harness>) {
  h.store.loadChat(h.ctx)
  await vi.waitFor(() => expect(h.store.get().transcript.length).toBeGreaterThan(0))
}

describe('the saved conversation', () => {
  it('shows stored proposals as history that cannot be accepted, and sends the generation with the next request', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor, chatApi())
    await loaded(h)
    const state = h.store.get()
    expect(state.transcript).toHaveLength(1)
    expect(state.transcript[0]?.stored).toBe(true)
    expect(state.liveEntry).toBeNull()
    expect(state.activeProposalTurnId).toBeNull()
    expect(state.phase).toBe('idle')
    const before = serializeBody(editor)
    h.store.accept(h.ctx)
    expect(serializeBody(editor)).toBe(before)
    expect(h.outcome).not.toHaveBeenCalled()

    await firstProposal(h, editor)
    expect(bodyOf(h.assist, 0)).toMatchObject({ conversation_generation: 3 })
    expect(h.store.get().transcript).toHaveLength(2)
    expect(h.store.get().activeProposalTurnId).toBe('t1')
    expect(h.store.get().liveEntry).toBe(1)
  })

  it('keeps the transcript through new messages, selection changes, dismissing and editor destruction', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    await firstProposal(h, editor)
    select(editor, 'Then it rests')
    h.store.observeSelection(editor, readSelection(editor))
    expect(h.store.get().transcript).toHaveLength(2)

    h.store.reject(h.ctx)
    expect(h.store.get().transcript).toHaveLength(2)
    expect(h.store.get().transcript[1]?.outcome).toBe('dismissed')

    select(editor, 'quick brown fox jumps')
    h.answer({ markdown: null, reply: 'Looks fine.' })
    h.store.send(h.ctx, { message: 'Is it fine?' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('reply'))
    expect(h.store.get().transcript).toHaveLength(3)
    h.store.reject(h.ctx)
    expect(h.store.get().transcript).toHaveLength(3)

    editor.destroy()
    expect(api.clearAssistChat).not.toHaveBeenCalled()
    expect(h.store.get().transcript).toHaveLength(0)

    const reopened = open(DOCUMENT)
    const again = harness(reopened, api)
    await loaded(again)
    expect(api.assistChat).toHaveBeenCalledTimes(2)
    expect(again.store.get().transcript).toHaveLength(1)
  })

  it('New conversation clears the server and the panel, rejects an open proposal and uses the new generation', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    await firstProposal(h, editor)

    await expect(h.store.newConversation(h.ctx)).resolves.toBe(true)
    expect(api.clearAssistChat).toHaveBeenCalledWith('wc')
    expect(h.store.get().transcript).toHaveLength(0)
    expect(h.store.get().phase).toBe('idle')
    expect(h.outcome).toHaveBeenCalledWith('wc', 't1', 'rejected', 3)

    select(editor, 'quick brown fox jumps')
    h.answer({ markdown: 'swift fox leaps' })
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(bodyOf(h.assist, 1)).toMatchObject({ conversation_generation: 4 })
  })

  it('keeps the panel when starting a new conversation fails', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    api.clearAssistChat.mockRejectedValueOnce(new Error('offline'))
    const h = harness(editor, api)
    await loaded(h)
    await expect(h.store.newConversation(h.ctx)).resolves.toBe(false)
    expect(h.store.get().transcript).toHaveLength(1)
  })

  it('drops an answer the server did not save and reloads the conversation', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    select(editor, 'quick brown fox jumps')
    h.assist.mockResolvedValueOnce({ ...turnOf(1, { markdown: 'late text' }), saved: false })
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('dropped'))
    expect(h.store.get().proposal).toBeNull()
    expect(h.store.get().canApply).toBe(false)
    await vi.waitFor(() => expect(api.assistChat).toHaveBeenCalledTimes(2))
  })

  it('waits for the conversation to load before sending, so the answer is kept and saved', async () => {
    const editor = open(DOCUMENT)
    const load = deferred<{ generation: number; turns: (typeof STORED)[] }>()
    const api = chatApi()
    api.assistChat.mockReturnValueOnce(load.promise)
    const h = harness(editor, api)
    h.store.loadChat(h.ctx)
    select(editor, 'quick brown fox jumps')
    h.answer({ markdown: 'swift fox leaps' })
    h.store.send(h.ctx, { action: 'rewrite' })
    await Promise.resolve()
    expect(h.assist).not.toHaveBeenCalled()
    load.resolve({ generation: 5, turns: [] })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(bodyOf(h.assist, 0)).toMatchObject({ conversation_generation: 5 })
    expect(h.store.get().canApply).toBe(true)
  })

  it('sends without any earlier load by loading first, and keeps the answer', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor, chatApi(7, []))
    await firstProposal(h, editor)
    expect(bodyOf(h.assist, 0)).toMatchObject({ conversation_generation: 7 })
    expect(h.store.get().phase).toBe('proposal')
  })

  it('shows a readable state and sends nothing when the conversation cannot be loaded, then recovers', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    api.assistChat.mockRejectedValueOnce(new Error('offline'))
    const h = harness(editor, api)
    select(editor, 'quick brown fox jumps')
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().failure).not.toBeNull())
    expect(h.store.get().failure?.message).toMatch(/Could not load the conversation/)
    expect(h.store.get().chatStatus).toBe('failed')
    expect(h.assist).not.toHaveBeenCalled()
    h.store.loadChat(h.ctx)
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    h.answer({ markdown: 'swift fox leaps' })
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
  })

  it('keeps an answer the server could not save and says so', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor, chatApi())
    await loaded(h)
    select(editor, 'quick brown fox jumps')
    h.assist.mockResolvedValueOnce({
      ...turnOf(1, { markdown: 'swift fox leaps' }),
      saved: false,
      save_failed: true,
    })
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(h.store.get().canApply).toBe(true)
    expect(h.store.get().saveNotice).toBe(true)
    h.answer({ markdown: 'fox leaps' })
    h.store.followUp(h.ctx, { action: 'shorten' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('fox leaps'))
    expect(h.store.get().saveNotice).toBe(false)
  })

  it('invalidates an open proposal, its target and the request in flight when the working copy is published', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    await firstProposal(h, editor)
    const before = serializeBody(editor)
    const late = deferred<ReturnType<typeof turnOf>>()
    h.assist.mockReturnValueOnce(late.promise)
    h.store.followUp(h.ctx, { action: 'shorten' })
    expect(h.store.get().phase).toBe('pending')
    h.store.afterPublish(h.ctx)
    late.resolve(turnOf(9, { markdown: 'a late proposal' }))
    await Promise.resolve()
    await Promise.resolve()
    const state = h.store.get()
    expect(state.phase).toBe('idle')
    expect(state.proposal).toBeNull()
    expect(state.canApply).toBe(false)
    expect(state.activeProposalTurnId).toBeNull()
    h.store.accept(h.ctx)
    expect(serializeBody(editor)).toBe(before)
    expect(editor.view.dom.textContent).not.toContain('swift fox leaps')
    expect(editor.view.dom.textContent).not.toContain('a late proposal')
    await vi.waitFor(() => expect(api.assistChat).toHaveBeenCalledTimes(2))
  })

  it('does not bring back the history of a load that was released after a new conversation started', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const old = deferred<{ generation: number; turns: (typeof STORED)[] }>()
    api.assistChat.mockReturnValueOnce(old.promise)
    const h = harness(editor, api)
    h.store.loadChat(h.ctx)
    const clearing = h.store.newConversation(h.ctx)
    await Promise.resolve()
    await Promise.resolve()
    old.resolve({ generation: 3, turns: [STORED] })
    await expect(clearing).resolves.toBe(true)
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    expect(h.store.get().transcript).toHaveLength(0)
    select(editor, 'quick brown fox jumps')
    h.answer({ markdown: 'swift fox leaps' })
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(bodyOf(h.assist, 0)).toMatchObject({ conversation_generation: 4 })
  })

  it('clears local work and reloads instead of installing the clear generation when the pending load fails', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    const delayed = deferred<{ generation: number }>()
    api.clearAssistChat.mockReturnValueOnce(delayed.promise)
    const failing = deferred<{ generation: number; turns: (typeof STORED)[] }>()
    api.assistChat.mockReturnValueOnce(failing.promise)
    api.assistChat.mockResolvedValueOnce({ generation: 6, turns: [] })
    const clearing = h.store.newConversation(h.ctx)
    h.store.afterPublish(h.ctx)
    delayed.resolve({ generation: 1 })
    await Promise.resolve()
    failing.reject(new Error('503'))
    await expect(clearing).resolves.toBe(true)
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    expect(h.store.get().transcript).toHaveLength(0)
    select(editor, 'quick brown fox jumps')
    h.answer({ markdown: 'swift fox leaps' })
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(bodyOf(h.assist, 0)).toMatchObject({ conversation_generation: 6 })
  })

  it('keeps the request and the proposal usable when starting a new conversation fails', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    select(editor, 'quick brown fox jumps')
    const slow = deferred<ReturnType<typeof turnOf>>()
    h.assist.mockReturnValueOnce(slow.promise)
    h.store.send(h.ctx, { action: 'rewrite' })
    expect(h.store.get().phase).toBe('pending')
    api.clearAssistChat.mockRejectedValueOnce(new Error('500'))
    await expect(h.store.newConversation(h.ctx)).resolves.toBe(false)
    expect(h.store.get().phase).toBe('pending')
    slow.resolve(turnOf(1, { markdown: 'swift fox leaps' }))
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(h.store.get().canApply).toBe(true)
    api.clearAssistChat.mockRejectedValueOnce(new Error('500'))
    await expect(h.store.newConversation(h.ctx)).resolves.toBe(false)
    expect(h.outcome).not.toHaveBeenCalled()
    expect(h.store.get().canApply).toBe(true)
  })

  it('reports the stale dismissal of a proposal that can no longer be applied', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor, chatApi())
    await loaded(h)
    await firstProposal(h, editor, '# a heading')
    expect(h.store.get().canApply).toBe(false)
    h.store.reject(h.ctx)
    expect(h.outcome).toHaveBeenCalledWith('wc', 't1', 'rejected', 3)
    expect(h.store.get().transcript.at(-1)?.outcome).toBe('dismissed')
  })

  it('marks the previous proposal superseded when a refinement succeeds, and accepts only the new one', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor, chatApi())
    await loaded(h)
    await firstProposal(h, editor, 'swift fox leaps')
    h.answer({ markdown: 'fox leaps' })
    h.store.followUp(h.ctx, { action: 'shorten' })
    await vi.waitFor(() => expect(h.store.get().proposal).toBe('fox leaps'))
    expect(h.outcome).toHaveBeenCalledWith('wc', 't1', 'superseded', 3)
    const [, first, second] = h.store.get().transcript
    expect(first?.outcome).toBe('superseded')
    expect(second?.outcome).toBe('open')
    expect(h.store.get().activeProposalTurnId).toBe('t2')
    expect(h.store.get().liveEntry).toBe(2)
    h.store.accept(h.ctx)
    expect(h.outcome).toHaveBeenCalledWith('wc', 't2', 'accepted', 3)
    expect(h.store.get().transcript[2]?.outcome).toBe('accepted')
  })

  it('does not supersede the open proposal when the follow-up only answers', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor, chatApi())
    await loaded(h)
    await firstProposal(h, editor)
    h.answer({ markdown: null, reply: 'It reads well.' })
    h.store.followUp(h.ctx, { message: 'Is it fine?' })
    await vi.waitFor(() => expect(h.store.get().answer).toBe('It reads well.'))
    expect(h.outcome).not.toHaveBeenCalled()
    expect(h.store.get().transcript[1]?.outcome).toBe('open')
  })

  it('asks again for a stored non-selection proposal by sending its question as a new request', async () => {
    const editor = open(DOCUMENT)
    const h = harness(
      editor,
      chatApi(3, [{ ...STORED, kind: 'insert' as never, asked: 'add an intro' }]),
    )
    await loaded(h)
    const message = vi.fn(async () => ({
      kind: 'reply' as const,
      turn_id: 'm1',
      reply: 'Sure.',
      operation: null,
      insertion: null,
      figure_html: null,
      summary: null,
      routing_turn_id: null,
      base_revision: 1,
      charged: 'settled' as const,
      saved: true,
    }))
    h.ctx.api.assistMessage = message as unknown as typeof h.ctx.api.assistMessage
    expect(h.store.askFromHistory(h.ctx, 0)).toBe('sent')
    await vi.waitFor(() => expect(message).toHaveBeenCalledTimes(1))
    expect((message.mock.calls[0] as unknown[])[1]).toMatchObject({
      message: 'add an intro',
      conversation_generation: 3,
    })
  })

  it('does not send a stored selection-based request without a selection, and sends the original action against one', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor, chatApi(3, [{ ...STORED, asked: 'shorten' }]))
    await loaded(h)
    expect(h.store.askFromHistory(h.ctx, 0)).toBe('needs-selection')
    expect(h.assist).not.toHaveBeenCalled()
    expect(h.store.get().phase).toBe('idle')

    select(editor, 'quick brown fox jumps')
    h.answer({ markdown: 'swift fox leaps' })
    expect(h.store.askFromHistory(h.ctx, 0)).toBe('sent')
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(bodyOf(h.assist, 0)).toMatchObject({ action: 'shorten' })
    expect(bodyOf(h.assist, 0).message).toBeUndefined()
  })

  it('retries a free-text rewrite against the selection through the routed message so the conversation reaches the model', async () => {
    const editor = open(DOCUMENT)
    const h = harness(editor, chatApi(3, [{ ...STORED, asked: 'make it friendlier' }]))
    await loaded(h)
    const message = vi.fn(async () => ({
      ...turnOf(1, { markdown: 'swift fox leaps' }),
      kind: 'rewrite' as const,
      insertion: null,
      figure_html: null,
      summary: null,
      routing_turn_id: null,
    }))
    h.ctx.api.assistMessage = message as unknown as typeof h.ctx.api.assistMessage
    select(editor, 'quick brown fox jumps')
    expect(h.store.askFromHistory(h.ctx, 0)).toBe('sent')
    await vi.waitFor(() => expect(message).toHaveBeenCalledTimes(1))
    expect(h.assist).not.toHaveBeenCalled()
    expect((message.mock.calls[0] as unknown[])[1]).toMatchObject({
      message: 'make it friendlier',
      conversation_generation: 3,
    })
  })

  it('retries a free-text rewrite as a fresh request against the selection even while a summary is open', async () => {
    const editor = open(DOCUMENT)
    const assistSummary = vi.fn(async () => ({
      turn_id: 's1',
      reply: 'Added a summary.',
      summary: 'A short summary.',
      base_revision: 1,
      charged: 'settled' as const,
      saved: true,
    }))
    const h = harness(editor, {
      ...chatApi(3, [{ ...STORED, asked: 'make it friendlier' }]),
      assistSummary,
    })
    await loaded(h)
    h.store.sendSummary(h.ctx)
    await vi.waitFor(() => expect(h.store.get().phase).toBe('summary'))
    const message = vi.fn(async () => ({
      ...turnOf(1, { markdown: 'swift fox leaps' }),
      kind: 'rewrite' as const,
      insertion: null,
      figure_html: null,
      summary: null,
      routing_turn_id: null,
    }))
    h.ctx.api.assistMessage = message as unknown as typeof h.ctx.api.assistMessage
    select(editor, 'quick brown fox jumps')
    expect(h.store.askFromHistory(h.ctx, 0)).toBe('sent')
    await vi.waitFor(() => expect(message).toHaveBeenCalledTimes(1))
    const body = (message.mock.calls[0] as unknown[])[1] as Record<string, unknown>
    expect(body).toMatchObject({ message: 'make it friendlier', conversation_generation: 3 })
    expect(body.selection).toMatchObject({ markdown: expect.stringContaining('quick brown fox') })
    expect(body.summary_history).toBeUndefined()
    expect(h.outcome).toHaveBeenCalledWith('wc', 's1', 'rejected', 3)
  })

  it('waits for a reload in progress before sending and keeps an answer that could not be saved', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    select(editor, 'quick brown fox jumps')
    h.assist.mockResolvedValueOnce({ ...turnOf(1, { markdown: 'first' }), saved: false })
    const reload = deferred<{ generation: number; turns: (typeof STORED)[] }>()
    api.assistChat.mockReturnValueOnce(reload.promise)
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('dropped'))
    select(editor, 'quick brown fox jumps')
    h.assist.mockResolvedValueOnce({
      ...turnOf(2, { markdown: 'unsaved but valid' }),
      saved: false,
      save_failed: true,
    })
    h.store.send(h.ctx, { action: 'rewrite' })
    await Promise.resolve()
    expect(h.assist).toHaveBeenCalledTimes(1)
    reload.resolve({ generation: 4, turns: [] })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(bodyOf(h.assist, 1)).toMatchObject({ conversation_generation: 4 })
    expect(h.store.get().transcript.map((entry) => entry.turnId)).toContain('t2')
    expect(h.store.get().saveNotice).toBe(true)
  })

  it('does not let a delayed clear response roll the generation back over a newer publish', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    const delayed = deferred<{ generation: number }>()
    api.clearAssistChat.mockReturnValueOnce(delayed.promise)
    api.assistChat.mockResolvedValue({ generation: 5, turns: [] })
    const clearing = h.store.newConversation(h.ctx)
    h.store.afterPublish(h.ctx)
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    delayed.resolve({ generation: 4 })
    await clearing
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    select(editor, 'quick brown fox jumps')
    h.answer({ markdown: 'swift fox leaps' })
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(bodyOf(h.assist, 0)).toMatchObject({ conversation_generation: 5 })
  })

  it('lets a publish that is already loading win over a clear response that arrives later with a lower generation', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    const delayed = deferred<{ generation: number }>()
    api.clearAssistChat.mockReturnValueOnce(delayed.promise)
    const load = deferred<{ generation: number; turns: (typeof STORED)[] }>()
    api.assistChat.mockReturnValueOnce(load.promise)
    api.assistChat.mockResolvedValueOnce({ generation: 2, turns: [] })
    const clearing = h.store.newConversation(h.ctx)
    h.store.afterPublish(h.ctx)
    expect(h.store.get().chatStatus).toBe('loading')
    delayed.resolve({ generation: 1 })
    await clearing
    load.resolve({ generation: 2, turns: [] })
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    select(editor, 'quick brown fox jumps')
    h.answer({ markdown: 'swift fox leaps' })
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(bodyOf(h.assist, 0)).toMatchObject({ conversation_generation: 2 })
  })

  it('never installs the clear response generation, even when the competing load failed before it arrived', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    const delayed = deferred<{ generation: number }>()
    api.clearAssistChat.mockReturnValueOnce(delayed.promise)
    api.assistChat.mockRejectedValueOnce(new Error('503'))
    api.assistChat.mockResolvedValueOnce({ generation: 6, turns: [] })
    const clearing = h.store.newConversation(h.ctx)
    h.store.afterPublish(h.ctx)
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('failed'))
    delayed.resolve({ generation: 1 })
    await clearing
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    select(editor, 'quick brown fox jumps')
    h.answer({ markdown: 'swift fox leaps' })
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().phase).toBe('proposal'))
    expect(bodyOf(h.assist, 0)).toMatchObject({ conversation_generation: 6 })
  })

  it('leaves work created after a publish alone when an older clear response arrives', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    const delayed = deferred<{ generation: number }>()
    api.clearAssistChat.mockReturnValueOnce(delayed.promise)
    api.assistChat.mockResolvedValue({ generation: 5, turns: [] })
    const clearing = h.store.newConversation(h.ctx)
    h.store.afterPublish(h.ctx)
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    await firstProposal(h, editor)
    expect(bodyOf(h.assist, 0)).toMatchObject({ conversation_generation: 5 })
    delayed.resolve({ generation: 4 })
    await clearing
    expect(h.store.get().phase).toBe('proposal')
    expect(h.store.get().canApply).toBe(true)
    expect(h.outcome).not.toHaveBeenCalled()
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    h.store.accept(h.ctx)
    expect(serializeBody(editor)).toContain('swift fox leaps')
    expect(h.outcome).toHaveBeenCalledWith('wc', 't1', 'accepted', 5)
  })

  it('clears a proposal made under the generation the delayed clear erased, and reports it rejected', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi(4, [])
    const h = harness(editor, api)
    h.store.loadChat(h.ctx)
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    const delayed = deferred<{ generation: number }>()
    api.clearAssistChat.mockReturnValueOnce(delayed.promise)
    const clearing = h.store.newConversation(h.ctx)
    await firstProposal(h, editor)
    delayed.resolve({ generation: 5 })
    await clearing
    expect(h.store.get().phase).toBe('idle')
    expect(h.store.get().transcript).toHaveLength(0)
    const before = serializeBody(editor)
    h.store.accept(h.ctx)
    expect(serializeBody(editor)).toBe(before)
    expect(h.outcome).toHaveBeenCalledWith('wc', 't1', 'rejected', 4)
  })

  it('clears a proposal made after a publish loaded generation 4 when the clear that commits 5 arrives', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    const delayed = deferred<{ generation: number }>()
    api.clearAssistChat.mockReturnValueOnce(delayed.promise)
    api.assistChat.mockResolvedValueOnce({ generation: 4, turns: [] })
    const clearing = h.store.newConversation(h.ctx)
    h.store.afterPublish(h.ctx)
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    await firstProposal(h, editor)
    delayed.resolve({ generation: 5 })
    await clearing
    expect(h.store.get().phase).toBe('idle')
    const before = serializeBody(editor)
    h.store.accept(h.ctx)
    expect(serializeBody(editor)).toBe(before)
  })

  it('keeps a live proposal live, not stored history, when the reload returns the same turn', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    const delayed = deferred<{ generation: number }>()
    api.clearAssistChat.mockReturnValueOnce(delayed.promise)
    api.assistChat.mockResolvedValue({
      generation: 5,
      turns: [
        {
          ...STORED,
          turn_id: 't1',
          asked: 'Rewrite',
          answered: 'reply 1',
          proposal: 'swift fox leaps',
        },
      ],
    })
    const clearing = h.store.newConversation(h.ctx)
    h.store.afterPublish(h.ctx)
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    await firstProposal(h, editor)
    delayed.resolve({ generation: 4 })
    await clearing
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    const entry = h.store.get().transcript.find((item) => item.turnId === 't1')
    expect(entry?.stored).not.toBe(true)
    expect(h.store.get().activeProposalTurnId).toBe('t1')
    expect(h.store.get().liveEntry).not.toBeNull()
    h.store.accept(h.ctx)
    expect(serializeBody(editor)).toContain('swift fox leaps')
  })

  describe.each([0, 1, 2, 3, 4])(
    'a clear to a higher generation arriving %i ticks after an answer resolved',
    (ticks) => {
      async function schedule(follow: boolean) {
        const editor = open(DOCUMENT)
        const api = chatApi(4, [])
        const h = harness(editor, api)
        h.store.loadChat(h.ctx)
        await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
        if (follow) await firstProposal(h, editor)
        const delayed = deferred<{ generation: number }>()
        api.clearAssistChat.mockReturnValueOnce(delayed.promise)
        const clearing = h.store.newConversation(h.ctx)
        const late = deferred<ReturnType<typeof turnOf>>()
        h.assist.mockReturnValueOnce(late.promise)
        if (follow) {
          h.store.followUp(h.ctx, { action: 'shorten' })
        } else {
          select(editor, 'quick brown fox jumps')
          h.store.send(h.ctx, { action: 'rewrite' })
        }
        late.resolve(turnOf(follow ? 2 : 1, { markdown: 'fox leaps' }))
        for (let i = 0; i < ticks; i += 1) await Promise.resolve()
        delayed.resolve({ generation: 5 })
        await clearing
        await new Promise((resolve) => setTimeout(resolve, 0))
        return { editor, h }
      }

      it('never leaves the answer acceptable and reports it rejected once', async () => {
        const { editor, h } = await schedule(false)
        expect(h.store.get().proposal).toBeNull()
        const before = serializeBody(editor)
        h.store.accept(h.ctx)
        expect(serializeBody(editor)).toBe(before)
        const rejected = h.outcome.mock.calls.filter(
          (call) => (call as unknown[])[2] === 'rejected',
        )
        expect(rejected.filter((call) => (call as unknown[])[1] === 't1')).toHaveLength(1)
      })

      it('never brings back the proposal held behind a follow-up', async () => {
        const { editor, h } = await schedule(true)
        expect(h.store.get().proposal).toBeNull()
        h.store.cancel(editor)
        const before = serializeBody(editor)
        h.store.accept(h.ctx)
        expect(serializeBody(editor)).toBe(before)
        expect(h.store.get().phase).not.toBe('proposal')
        const reports = h.outcome.mock.calls.filter((call) => (call as unknown[])[1] === 't1')
        expect(reports).toHaveLength(1)
      })
    },
  )

  it('retries from the Try again action after a reload failed, even though an older generation is known', async () => {
    const editor = open(DOCUMENT)
    const api = chatApi()
    const h = harness(editor, api)
    await loaded(h)
    select(editor, 'quick brown fox jumps')
    h.assist.mockResolvedValueOnce({ ...turnOf(1, { markdown: 'first' }), saved: false })
    api.assistChat.mockRejectedValueOnce(new Error('offline'))
    h.store.send(h.ctx, { action: 'rewrite' })
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('failed'))
    const calls = api.assistChat.mock.calls.length
    h.store.loadChat(h.ctx)
    await vi.waitFor(() => expect(h.store.get().chatStatus).toBe('ready'))
    expect(api.assistChat.mock.calls.length).toBe(calls + 1)
  })
})
