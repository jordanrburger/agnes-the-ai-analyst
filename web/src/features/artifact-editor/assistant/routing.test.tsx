import { Editor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../api/errors'
import { serializeBody } from '../document'
import { editorExtensions } from '../extensions'
import type { EditorSlotContext } from '../slots'
import {
  applyRange,
  candidateHolds,
  insertDiagram,
  insertMarkdown,
  type RangeChange,
} from '../transaction'
import { focusEditBlock, showEdit } from './editPreview'
import { applyEdit, blockParser } from './applyEdit'
import { buildCandidate, changeSummary, type EditOperation } from './blockEdit'
import { storeFor } from './store'
import { documentSnapshot } from './summary'
import { AssistantPanel } from './AssistantPanel'
import { chatMocks } from './chatMocks'

const made: Editor[] = []

const SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 300" width="760" height="300">' +
  '<text x="1" y="1">Voda</text></svg>'
const FIGURE = `<figure class="agnes-diagram" data-agnes-diagram="1"><figcaption>Koloběh vody</figcaption>${SVG}</figure>`
const DOCUMENT =
  '# Plan\n\nThe quick brown fox jumps over the lazy dog.\n\nSecond paragraph here.\n'
const PM_ASK = 'udělej mi schéma koloběhu vody v přírodě'

function open(markdown = DOCUMENT): Editor {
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
  act(() => {
    editor.commands.setTextSelection(found as { from: number; to: number })
  })
}

function cursorIn(editor: Editor, needle: string) {
  let at = -1
  editor.state.doc.descendants((node, pos) => {
    const found = node.isText ? (node.text ?? '').indexOf(needle) : -1
    if (found >= 0) at = pos + found + 1
  })
  act(() => {
    editor.commands.setTextSelection(at)
  })
}

function turn(kind: string, extra: Record<string, unknown> = {}) {
  return {
    kind,
    turn_id: `t-${kind}`,
    reply: `Reply for ${kind}.`,
    operation: null,
    insertion: null,
    figure_html: null,
    routing_turn_id: null,
    base_revision: 1,
    charged: 'settled' as const,
    ...extra,
  }
}

function mount(
  editor: Editor,
  api: Record<string, ReturnType<typeof vi.fn>>,
  extra: Record<string, unknown> = {},
) {
  const ctx = {
    editor,
    workingCopyId: 'wc',
    getGeneration: () => 0,
    getReadiness: () => 'ready',
    getRevision: () => 1,
    getFrontMatter: () => '',
    getMode: () => 'document',
    applyEdit: (operations: EditOperation[], expected: PmNode) =>
      applyEdit(editor, operations, expected, editorExtensions),
    editHolds: (candidate: PmNode) => candidateHolds(candidate, editorExtensions),
    ...extra,
    applyRange: (change: RangeChange) => applyRange(editor, change, editorExtensions),
    insertDiagram: (position: number, figure: string) =>
      insertDiagram(editor, position, figure, editorExtensions),
    insertMarkdown: (position: number, markdown: string) =>
      insertMarkdown(editor, position, markdown, editorExtensions),
    api: {
      assistOutcome: vi.fn(async () => undefined),
      assistChat: vi.fn(async () => ({ generation: 0, turns: [] })),
      clearAssistChat: vi.fn(async () => ({ generation: 1 })),
      ...api,
    },
  } as unknown as EditorSlotContext
  return render(<AssistantPanel context={ctx} configured />)
}

afterEach(() => {
  while (made.length) made.pop()?.destroy()
})

async function send(text: string) {
  await userEvent.type(screen.getByRole('textbox'), text)
  await userEvent.click(screen.getByRole('button', { name: 'Send' }))
}

describe('the composer always sends when message routing is on', () => {
  it('sends a drawing request with nothing selected and adds the diagram on Accept', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () => turn('diagram', { figure_html: FIGURE }))
    mount(editor, { assistMessage })
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    await userEvent.type(screen.getByRole('textbox'), PM_ASK)
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByRole('img', { name: 'Koloběh vody' })).toBeInTheDocument()
    const body = (assistMessage.mock.calls[0] as unknown[])[1] as Record<string, unknown>
    expect(body.message).toBe(PM_ASK)
    expect(body.selection).toBeUndefined()
    expect(body.anchor_kind).toBe('end')
    expect(body.document_snapshot).toBeUndefined()
    const blocks = body.blocks as { type: string; replaceable: boolean; markdown: string }[]
    expect(blocks.map((block) => block.type)).toEqual(['heading', 'paragraph', 'paragraph'])
    expect(blocks[1]).toEqual({
      type: 'paragraph',
      replaceable: true,
      markdown: 'The quick brown fox jumps over the lazy dog.',
    })
    expect(screen.getByRole('textbox')).toHaveValue('')
    await userEvent.click(screen.getByRole('button', { name: 'Accept' }))
    expect(serializeBody(editor)).toContain(FIGURE)
  })

  it('sends the selected heading with the same message and shows a diagram, not a rewrite', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () => turn('diagram', { figure_html: FIGURE }))
    mount(editor, { assistMessage })
    select(editor, 'Plan')
    await send(PM_ASK)
    expect(await screen.findByRole('img', { name: 'Koloběh vody' })).toBeInTheDocument()
    const body = (assistMessage.mock.calls[0] as unknown[])[1] as {
      selection: { markdown: string }
      anchor_kind: string
    }
    expect(body.selection.markdown).toContain('Plan')
    expect(body.anchor_kind).toBe('after_selection')
    expect(screen.queryByText('Copy text')).not.toBeInTheDocument()
  })

  it('turns a rewrite into the proposal card and lets a follow-up chip use the selection thread', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () =>
      turn('rewrite', { operation: { kind: 'replace', markdown: 'A quick fox.' } }),
    )
    const assist = vi.fn(async () => ({
      turn_id: 't2',
      reply: 'Even shorter.',
      operation: { kind: 'replace' as const, markdown: 'A fox.' },
      base_revision: 1,
      charged: 'settled' as const,
      comment: null,
    }))
    mount(editor, { assistMessage, assist })
    select(editor, 'The quick brown fox jumps over the lazy dog.')
    await send('make it shorter')
    expect(await screen.findByText('A quick fox.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Shorten' }))
    await waitFor(() => expect(assist).toHaveBeenCalledTimes(1))
    const body = (assist.mock.calls[0] as unknown[])[1] as {
      history: { proposal_markdown: string }[]
    }
    expect(body.history).toHaveLength(1)
    expect(body.history[0]?.proposal_markdown).toBe('A quick fox.')
  })

  it('shows where an insert will go, accepts it as one step, undoes it, and goes stale on an edit in the anchor', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () =>
      turn('insert', { insertion: { markdown: 'A short intro.', anchor_kind: 'after_cursor' } }),
    )
    mount(editor, { assistMessage })
    cursorIn(editor, 'quick')
    await send('add a short intro')
    expect(await screen.findByText(/Will be added after “The quick brown fox/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Accept' }))
    const added = serializeBody(editor)
    expect(added.indexOf('A short intro.')).toBeGreaterThan(added.indexOf('lazy dog.'))
    expect(added.indexOf('A short intro.')).toBeLessThan(added.indexOf('Second paragraph'))
    act(() => {
      editor.commands.undo()
    })
    expect(serializeBody(editor)).not.toContain('A short intro.')
  })

  it('goes stale with Ask again when the anchor paragraph is deleted before Accept', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () =>
      turn('insert', { insertion: { markdown: 'A short intro.', anchor_kind: 'after_cursor' } }),
    )
    mount(editor, { assistMessage })
    cursorIn(editor, 'quick')
    await send('add a short intro')
    await screen.findByRole('button', { name: 'Accept' })
    act(() => {
      const range = rangeOf(editor, SENTENCE)
      editor.commands.deleteRange({ from: range.from - 1, to: range.to + 1 })
    })
    expect(screen.queryByRole('button', { name: 'Accept' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Ask again' }))
    expect(assistMessage).toHaveBeenCalledTimes(2)
  })

  it('sends an unreadable selection as a selectionless message anchored after its end', async () => {
    const editor = open('# Plan\n\n| a | b |\n| - | - |\n| 1 | 2 |\n\nAfter the table.\n')
    const assistMessage = vi.fn(async () => turn('reply'))
    mount(editor, { assistMessage })
    act(() => {
      editor.commands.setTextSelection({ from: 2, to: editor.state.doc.content.size - 2 })
    })
    expect(screen.getByTestId('assistant-context')).toHaveTextContent('On the whole document')
    await send('tighten this')
    await screen.findByText('Reply for reply.')
    const body = (assistMessage.mock.calls[0] as unknown[])[1] as Record<string, unknown>
    expect(body.selection).toBeUndefined()
    expect(body.anchor_kind).toBe('after_selection')
  })

  it('sends a select-all message', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () => turn('reply'))
    mount(editor, { assistMessage })
    act(() => {
      editor.commands.selectAll()
    })
    await send('what is this?')
    await screen.findByText('Reply for reply.')
    expect(assistMessage).toHaveBeenCalledTimes(1)
  })

  it('keeps the draft when the server refuses the request', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () => {
      throw new ApiError('nope', 404, [], { error: 'artifact_web_editor_disabled' })
    })
    mount(editor, { assistMessage })
    await send('add a short intro')
    await waitFor(() => expect(assistMessage).toHaveBeenCalled())
    expect(screen.getByRole('textbox')).toHaveValue('add a short intro')
  })

  it('clears the composer the moment the message is sent', async () => {
    const editor = open()
    const assistMessage = vi.fn(() => new Promise(() => undefined))
    mount(editor, { assistMessage })
    await send('add a short intro')
    expect(assistMessage).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('textbox')).toHaveValue('')
  })

  it('does not put the refused text back over something typed meanwhile', async () => {
    const editor = open()
    let refuse: (error: unknown) => void = () => undefined
    const assistMessage = vi.fn(
      () =>
        new Promise((_resolve, reject) => {
          refuse = reject
        }),
    )
    mount(editor, { assistMessage })
    await send('add a short intro')
    await userEvent.type(screen.getByRole('textbox'), 'something else')
    await act(async () => {
      refuse(new ApiError('nope', 500, [], { error: 'boom' }))
    })
    await waitFor(() => expect(screen.getByRole('textbox')).toHaveValue('something else'))
  })

  it('puts the message back when the wait is cancelled', async () => {
    const editor = open()
    const assistMessage = vi.fn(() => new Promise(() => undefined))
    mount(editor, { assistMessage })
    await send('add a short intro')
    expect(screen.getByRole('textbox')).toHaveValue('')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel waiting' }))
    expect(screen.getByRole('textbox')).toHaveValue('add a short intro')
  })

  it('does not put a cancelled message over new text', async () => {
    const editor = open()
    const assistMessage = vi.fn(() => new Promise(() => undefined))
    mount(editor, { assistMessage })
    await send('add a short intro')
    await userEvent.type(screen.getByRole('textbox'), 'other')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel waiting' }))
    expect(screen.getByRole('textbox')).toHaveValue('other')
  })

  it('sends the text near the anchor with the message', async () => {
    const editor = open('# Plan\n\nIntro words.\n\nWorkflow: collect, check, ship.\n')
    const assistMessage = vi.fn(async () => turn('reply'))
    mount(editor, { assistMessage })
    cursorIn(editor, 'Workflow')
    await send('draw the process above')
    const body = (assistMessage.mock.calls[0] as unknown[])[1] as { nearby_context?: string }
    expect(body.nearby_context).toContain('Workflow: collect, check, ship.')
    expect(body.nearby_context).toContain('Intro words.')
  })

  it('shows a reply as an Agnes bubble', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () => turn('reply'))
    mount(editor, { assistMessage })
    await send('what is this about?')
    expect(await screen.findByText('Reply for reply.')).toBeInTheDocument()
  })
})

describe('a structure-changing rewrite', () => {
  it('offers to insert it below the selection instead of a dead end', async () => {
    const editor = open()
    const assist = vi.fn(async () => ({
      turn_id: 't1',
      reply: 'Here.',
      operation: { kind: 'replace' as const, markdown: '## Water\n\nRain falls.' },
      base_revision: 1,
      charged: 'settled' as const,
      comment: null,
    }))
    mount(editor, { assist })
    select(editor, 'The quick brown fox jumps over the lazy dog.')
    await userEvent.click(screen.getByRole('button', { name: 'Rewrite' }))
    const insert = await screen.findByRole('button', { name: 'Insert below the selection' })
    expect(screen.getByRole('button', { name: 'Copy text' })).toBeInTheDocument()
    await userEvent.click(insert)
    const text = serializeBody(editor)
    expect(text).toContain('The quick brown fox jumps over the lazy dog.')
    expect(text.indexOf('Rain falls.')).toBeGreaterThan(text.indexOf('lazy dog.'))
    expect(text.indexOf('Rain falls.')).toBeLessThan(text.indexOf('Second paragraph'))
  })
})

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

const SENTENCE = 'The quick brown fox jumps over the lazy dog.'

function rewriteTurn(markdown: string, id = 't-rewrite') {
  return turn('rewrite', { turn_id: id, operation: { kind: 'replace', markdown } })
}

describe('a request lives on after the selection moves', () => {
  it('delivers an insert that was sent from a selection after the person clicked elsewhere', async () => {
    const editor = open()
    const pending = deferred<ReturnType<typeof turn>>()
    const assistMessage = vi.fn(() => pending.promise)
    mount(editor, { assistMessage })
    select(editor, 'quick')
    await send('add a short intro')
    select(editor, 'Second')
    pending.resolve(
      turn('insert', { insertion: { markdown: 'A short intro.', anchor_kind: 'after_selection' } }),
    )
    expect(await screen.findByText(/Will be added after “The quick brown fox/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Accept' }))
    const text = serializeBody(editor)
    expect(text.indexOf('A short intro.')).toBeGreaterThan(text.indexOf('lazy dog.'))
    expect(text.indexOf('A short intro.')).toBeLessThan(text.indexOf('Second paragraph'))
  })

  it('keeps a rewrite proposal when other text is selected before the answer arrives', async () => {
    const editor = open()
    const pending = deferred<ReturnType<typeof turn>>()
    mount(editor, { assistMessage: vi.fn(() => pending.promise) })
    select(editor, SENTENCE)
    await send('make it shorter')
    select(editor, 'Second')
    pending.resolve(rewriteTurn('A quick fox.'))
    expect(await screen.findByText('A quick fox.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Accept' }))
    expect(serializeBody(editor)).toContain('A quick fox.')
  })

  it('keeps a drawing that was sent from a selection when the cursor moves', async () => {
    const editor = open()
    const pending = deferred<ReturnType<typeof turn>>()
    mount(editor, { assistMessage: vi.fn(() => pending.promise) })
    select(editor, 'Plan')
    await send(PM_ASK)
    cursorIn(editor, 'Second')
    pending.resolve(turn('diagram', { figure_html: FIGURE }))
    expect(await screen.findByRole('img', { name: 'Koloběh vody' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Accept' }))
    expect(serializeBody(editor)).toContain(FIGURE)
  })

  it('offers one-click Ask again when the asked text was edited, and re-sends the current text', async () => {
    const editor = open()
    const pending = deferred<ReturnType<typeof turn>>()
    const assistMessage = vi
      .fn()
      .mockImplementationOnce(() => pending.promise)
      .mockImplementation(async () => rewriteTurn('A fox.', 't-second'))
    mount(editor, { assistMessage })
    select(editor, SENTENCE)
    await send('make it shorter')
    act(() => {
      editor.commands.insertContentAt(editor.state.selection.from + 4, 'very ')
    })
    pending.resolve(rewriteTurn('A quick fox.'))
    expect(await screen.findByText('A quick fox.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Accept' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Ask again' }))
    await waitFor(() => expect(assistMessage).toHaveBeenCalledTimes(2))
    const body = (assistMessage.mock.calls[1] as unknown[])[1] as {
      message: string
      selection: { markdown: string }
    }
    expect(body.message).toBe('make it shorter')
    expect(body.selection.markdown).toContain('very')
    expect(await screen.findByRole('button', { name: 'Accept' })).toBeInTheDocument()
  })

  it('offers Insert instead when the whole asked text was deleted', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () => rewriteTurn('A quick fox.'))
    mount(editor, { assistMessage })
    select(editor, SENTENCE)
    await send('make it shorter')
    await screen.findByText('A quick fox.')
    act(() => {
      editor.commands.deleteSelection()
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Insert instead' }))
    expect(serializeBody(editor)).toContain('A quick fox.')
  })

  it('reports the real outcome of an open proposal after a replacement request failed and it was restored', async () => {
    const editor = open()
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi
      .fn()
      .mockImplementationOnce(async () =>
        turn('insert', { insertion: { markdown: 'First.', anchor_kind: 'end' } }),
      )
      .mockImplementationOnce(async () => {
        throw new Error('boom')
      })
    mount(editor, { assistMessage, assistOutcome })
    await send('add a first line')
    await screen.findByRole('button', { name: 'Accept' })
    await send('and one more')
    await waitFor(() => expect(assistMessage).toHaveBeenCalledTimes(2))
    await userEvent.click(await screen.findByRole('button', { name: 'Accept' }))
    expect(assistOutcome).toHaveBeenCalledTimes(1)
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't-insert', 'accepted', 0)
  })

  it('keeps an open proposal actionable and reports nothing when a new message only gets a reply', async () => {
    const editor = open()
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi
      .fn()
      .mockImplementationOnce(async () =>
        turn('insert', { insertion: { markdown: 'First.', anchor_kind: 'end' } }),
      )
      .mockImplementation(async () => turn('reply'))
    mount(editor, { assistMessage, assistOutcome })
    await send('add a first line')
    await screen.findByRole('button', { name: 'Accept' })
    await send('and what else?')
    await screen.findByText('Reply for reply.')
    expect(assistOutcome).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Accept' })).toBeInTheDocument()
    expect(screen.getByTestId('assistant-proposal')).toHaveTextContent('First.')
  })
})

describe('placement and long documents', () => {
  it('sends the frozen anchor kind for a selection and labels where the insert goes', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () =>
      turn('insert', { insertion: { markdown: 'After it.', anchor_kind: 'after_selection' } }),
    )
    mount(editor, { assistMessage })
    select(editor, 'quick brown')
    await send('add a sentence')
    expect(await screen.findByText(/Will be added after “The quick brown fox/)).toBeInTheDocument()
    const body = (assistMessage.mock.calls[0] as unknown[])[1] as { anchor_kind: string }
    expect(body.anchor_kind).toBe('after_selection')
  })

  it('shows Ask again when the cursor paragraph is deleted before the answer arrives', async () => {
    const editor = open()
    const pending = deferred<ReturnType<typeof turn>>()
    const assistMessage = vi.fn(() => pending.promise)
    mount(editor, { assistMessage })
    cursorIn(editor, 'quick')
    await send('add a short intro')
    act(() => {
      const range = rangeOf(editor, SENTENCE)
      editor.commands.deleteRange({ from: range.from - 1, to: range.to + 1 })
    })
    pending.resolve(
      turn('insert', { insertion: { markdown: 'Intro.', anchor_kind: 'after_cursor' } }),
    )
    expect(await screen.findByRole('button', { name: 'Ask again' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Accept' })).not.toBeInTheDocument()
  })

  it('keeps the draft and sends nothing for a document over the bound with nothing selected', async () => {
    const editor = open(`# Plan\n\n${'word '.repeat(4000)}\n`)
    const assistMessage = vi.fn()
    mount(editor, { assistMessage })
    await send('add a short intro')
    expect(assistMessage).not.toHaveBeenCalled()
    expect(await screen.findByText(/too long for Agnes to read in one go/)).toBeInTheDocument()
    expect(screen.getByRole('textbox')).toHaveValue('add a short intro')
  })

  it('still routes a selection in a document over the bound, names the rest as left out and keeps the draft on refusal', async () => {
    const editor = open(`# Plan\n\n${SENTENCE}\n\n${'word '.repeat(4000)}\n`)
    const assistMessage = vi.fn(async () => {
      throw new ApiError('nope', 429, [], { error: 'daily_limit' })
    })
    mount(editor, { assistMessage })
    select(editor, SENTENCE)
    await send('make it shorter')
    await waitFor(() => expect(assistMessage).toHaveBeenCalled())
    const body = (assistMessage.mock.calls[0] as unknown[])[1] as {
      document_snapshot: { markdown: string; excluded: string[] }
    }
    expect(body.document_snapshot).toEqual({ markdown: '', excluded: ['rest_of_document'] })
    expect(screen.getByRole('textbox')).toHaveValue('make it shorter')
  })

  it('shows a rewrite answer to a request without a selection as an error, not a silent reply', async () => {
    const editor = open()
    mount(editor, { assistMessage: vi.fn(async () => rewriteTurn('Something.')) })
    await send('tidy')
    expect(await screen.findByText(/no text was selected/)).toBeInTheDocument()
  })
})

describe('the document snapshot', () => {
  it('keeps empty table cells so columns do not shift', () => {
    const editor = open('| Item | Revenue | Cost |\n| --- | --- | --- |\n| A |  | 99 |\n')
    const { text } = documentSnapshot(editor)
    expect(text).toContain('A |  | 99')
  })

  it('never turns a bare web address into a link when inserted', () => {
    const editor = open('Plan\n')
    const result = insertMarkdown(
      editor,
      editor.state.doc.content.size,
      'See www.evil.example now.',
      editorExtensions,
    )
    expect(['applied', 'refused']).toContain(result)
    expect(JSON.stringify(editor.getJSON())).not.toContain('"type":"link"')
  })
})

function storeCtx(
  editor: Editor,
  api: Record<string, ReturnType<typeof vi.fn>>,
  revision = () => 1,
) {
  const ctx = {
    editor,
    workingCopyId: 'wc',
    getGeneration: () => 0,
    getReadiness: () => 'ready',
    getRevision: revision,
    getFrontMatter: () => '',
    getMode: () => 'document',
    applyEdit: (operations: EditOperation[], expected: PmNode) =>
      applyEdit(editor, operations, expected, editorExtensions),
    editHolds: (candidate: PmNode) => candidateHolds(candidate, editorExtensions),
    applyRange: (change: RangeChange) => applyRange(editor, change, editorExtensions),
    insertMarkdown: (position: number, markdown: string) =>
      insertMarkdown(editor, position, markdown, editorExtensions),
    api: { assistOutcome: vi.fn(async () => undefined), ...chatMocks(), ...api },
  } as unknown as EditorSlotContext
  return { ctx, store: storeFor(editor) }
}

function assistTurn(id: string, markdown: string) {
  return {
    turn_id: id,
    reply: `Reply ${id}`,
    operation: { kind: 'replace' as const, markdown },
    base_revision: 1,
    charged: 'settled' as const,
    comment: null,
  }
}

function rangeOf(editor: Editor, needle: string) {
  let range = { from: 0, to: 0 }
  editor.state.doc.descendants((node, pos) => {
    const at = node.isText ? (node.text ?? '').indexOf(needle) : -1
    if (at >= 0) range = { from: pos + at, to: pos + at + needle.length }
  })
  return range
}

describe('Ask again re-sends the whole request against the current text', () => {
  it('re-sends a comment request on the mapped target, not on the old comment range', async () => {
    const editor = open()
    const assist = vi
      .fn()
      .mockResolvedValueOnce(assistTurn('t1', 'A quick fox.'))
      .mockResolvedValue(assistTurn('t2', 'A fox.'))
    const { ctx, store } = storeCtx(editor, { assist })
    const range = rangeOf(editor, SENTENCE)
    store.send(ctx, { comment: { id: 'c1', range } })
    await waitFor(() => expect(store.get().phase).toBe('proposal'))
    act(() => {
      editor.commands.insertContentAt(1, 'New first words. ')
    })
    const shifted = rangeOf(editor, SENTENCE)
    act(() => {
      editor.commands.insertContentAt(shifted.from + 4, 'very ')
    })
    expect(store.rewriteStatus(editor)).toBe('edited')
    store.askRewriteAgain(ctx)
    await waitFor(() => expect(assist).toHaveBeenCalledTimes(2))
    const body = (assist.mock.calls[1] as unknown[])[1] as { selection: { markdown: string } }
    expect(body.selection.markdown).toContain('very')
    expect(body.selection.markdown).not.toContain('New first words')
  })

  it('re-sends the follow-up with the earlier turns as history', async () => {
    const editor = open()
    const assist = vi
      .fn()
      .mockResolvedValueOnce(assistTurn('t1', 'A quick fox.'))
      .mockResolvedValueOnce(assistTurn('t2', 'A fox.'))
      .mockResolvedValue(assistTurn('t3', 'Fox.'))
    const { ctx, store } = storeCtx(editor, { assist })
    select(editor, SENTENCE)
    store.send(ctx, { message: 'make it shorter' })
    await waitFor(() => expect(store.get().phase).toBe('proposal'))
    store.followUp(ctx, { message: 'even shorter' })
    await waitFor(() => expect(store.get().turnId).toBe('t2'))
    const range = rangeOf(editor, SENTENCE)
    act(() => {
      editor.commands.insertContentAt(range.from + 4, 'very ')
    })
    expect(store.rewriteStatus(editor)).toBe('edited')
    store.askRewriteAgain(ctx)
    await waitFor(() => expect(assist).toHaveBeenCalledTimes(3))
    const body = (assist.mock.calls[2] as unknown[])[1] as {
      message: string
      history: { instruction: string }[]
    }
    expect(body.message).toBe('even shorter')
    expect(body.history.map((item) => item.instruction)).toEqual(['make it shorter'])
  })

  it('treats a formatting-only edit of the target as an edit', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () => rewriteTurn('A quick fox.'))
    const { ctx, store } = storeCtx(editor, { assistMessage })
    select(editor, SENTENCE)
    store.sendRouted(ctx, { message: 'shorter' })
    await waitFor(() => expect(store.get().phase).toBe('proposal'))
    expect(store.rewriteStatus(editor)).toBe('live')
    select(editor, 'quick')
    act(() => {
      editor.commands.toggleBold()
    })
    expect(store.rewriteStatus(editor)).toBe('edited')
  })
})

describe('insert anchors', () => {
  it('stay valid when the anchor paragraph is typed in while waiting', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () =>
      turn('insert', { insertion: { markdown: 'Intro.', anchor_kind: 'after_cursor' } }),
    )
    const { ctx, store } = storeCtx(editor, { assistMessage })
    cursorIn(editor, 'quick')
    store.sendRouted(ctx, { message: 'add an intro' })
    act(() => {
      editor.commands.insertContentAt(editor.state.selection.from, 'very ')
    })
    await waitFor(() => expect(store.get().phase).toBe('insert'))
    expect(store.diagramLive(ctx)).toBe(true)
    store.accept(ctx)
    expect(serializeBody(editor)).toContain('Intro.')
  })

  it('stay at the true end when a paragraph is appended while waiting', async () => {
    const editor = open()
    const pending = deferred<ReturnType<typeof turn>>()
    const { ctx, store } = storeCtx(editor, { assistMessage: vi.fn(() => pending.promise) })
    store.sendRouted(ctx, { message: 'add an outro' })
    act(() => {
      editor.commands.insertContentAt(editor.state.doc.content.size, '<p>Appended later.</p>')
    })
    pending.resolve(turn('insert', { insertion: { markdown: 'Outro.', anchor_kind: 'end' } }))
    await waitFor(() => expect(store.get().phase).toBe('insert'))
    store.accept(ctx)
    const text = serializeBody(editor)
    expect(text.indexOf('Outro.')).toBeGreaterThan(text.indexOf('Appended later.'))
  })

  it('go stale when the anchor paragraph is deleted', async () => {
    const editor = open()
    const pending = deferred<ReturnType<typeof turn>>()
    const { ctx, store } = storeCtx(editor, { assistMessage: vi.fn(() => pending.promise) })
    cursorIn(editor, 'quick')
    store.sendRouted(ctx, { message: 'add an intro' })
    const range = rangeOf(editor, SENTENCE)
    act(() => {
      editor.commands.deleteRange({ from: range.from - 1, to: range.to + 1 })
    })
    pending.resolve(
      turn('insert', { insertion: { markdown: 'Intro.', anchor_kind: 'after_cursor' } }),
    )
    await waitFor(() => expect(store.get().phase).toBe('insert'))
    expect(store.diagramLive(ctx)).toBe(false)
  })
})

describe('a late answer after the follow-up thread ended', () => {
  it('shows the new proposal with Accept after the selection moved during a follow-up', async () => {
    const editor = open()
    const pending = deferred<ReturnType<typeof assistTurn>>()
    const assist = vi
      .fn()
      .mockResolvedValueOnce(assistTurn('t1', 'A quick fox.'))
      .mockImplementationOnce(() => pending.promise)
    const { ctx, store } = storeCtx(editor, { assist })
    select(editor, SENTENCE)
    store.send(ctx, { message: 'shorter' })
    await waitFor(() => expect(store.get().phase).toBe('proposal'))
    store.followUp(ctx, { message: 'even shorter' })
    select(editor, 'Second')
    pending.resolve(assistTurn('t2', 'A fox.'))
    await waitFor(() => expect(store.get().turnId).toBe('t2'))
    expect(store.get().phase).toBe('proposal')
    expect(store.get().canApply).toBe(true)
    store.accept(ctx)
    expect(serializeBody(editor)).toContain('A fox.')
  })
})

describe('a typed message while a proposal is open goes through the router', () => {
  it('turns "add a checklist below this" into an insert and supersedes the open rewrite', async () => {
    const editor = open()
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi
      .fn()
      .mockImplementationOnce(async () => rewriteTurn('A quick fox.'))
      .mockImplementation(async () =>
        turn('insert', {
          turn_id: 't-insert',
          insertion: { markdown: '- [ ] Call', anchor_kind: 'after_selection' },
        }),
      )
    mount(editor, { assistMessage, assistOutcome })
    select(editor, SENTENCE)
    await send('make it shorter')
    await screen.findByText('A quick fox.')
    await send('add a checklist below this')
    expect(await screen.findByText(/Will be added after “The quick brown fox/)).toBeInTheDocument()
    const body = (assistMessage.mock.calls[1] as unknown[])[1] as {
      selection: { markdown: string }
      history: { proposal_markdown: string }[]
    }
    expect(body.selection.markdown).toContain(SENTENCE)
    expect(body.history[0]?.proposal_markdown).toBe('A quick fox.')
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't-rewrite', 'superseded', 0)
    expect(screen.getByTestId('assistant-past-proposal')).toHaveTextContent('A quick fox.')
    expect(serializeBody(editor)).toContain(SENTENCE)
  })

  it('refines the open rewrite in the same thread when the router answers with a rewrite', async () => {
    const editor = open()
    const assistMessage = vi
      .fn()
      .mockImplementationOnce(async () => rewriteTurn('A quick fox.'))
      .mockImplementation(async () => rewriteTurn('A fox.', 't-second'))
    mount(editor, { assistMessage })
    select(editor, SENTENCE)
    await send('make it shorter')
    await screen.findByText('A quick fox.')
    await send('make it even shorter')
    await waitFor(() => expect(assistMessage).toHaveBeenCalledTimes(2))
    const body = (assistMessage.mock.calls[1] as unknown[])[1] as {
      history: { instruction: string }[]
    }
    expect(body.history.map((item) => item.instruction)).toEqual(['make it shorter'])
    expect(await screen.findByRole('button', { name: 'Shorten' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Accept' }))
    expect(serializeBody(editor)).toContain('A fox.')
    expect(serializeBody(editor)).not.toContain('A quick fox.')
  })

  it('refines an open summary through the router and supersedes it for another kind', async () => {
    const editor = open()
    const assistSummary = vi.fn(async () => ({
      turn_id: 's1',
      reply: 'Here.',
      summary: 'A long summary.',
      base_revision: 1,
      charged: 'settled' as const,
    }))
    const assistMessage = vi
      .fn()
      .mockImplementationOnce(async () => turn('summary', { turn_id: 's2', summary: 'Short.' }))
      .mockImplementation(async () =>
        turn('insert', { insertion: { markdown: 'A line.', anchor_kind: 'end' } }),
      )
    const { ctx, store } = storeCtx(editor, { assistSummary, assistMessage })
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    store.sendRouted(ctx, { message: 'make it shorter' })
    await waitFor(() => expect(store.get().turnId).toBe('s2'))
    expect(store.get().proposal).toBe('Short.')
    const body = (assistMessage.mock.calls[0] as unknown[])[1] as {
      summary_history: { proposal_markdown: string }[]
    }
    expect(body.summary_history[0]?.proposal_markdown).toBe('A long summary.')
    store.sendRouted(ctx, { message: 'add a line' })
    await waitFor(() => expect(store.get().phase).toBe('insert'))
  })

  it('leaves an open proposal untouched when the length preflight refuses the message', async () => {
    const editor = open()
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi.fn(async () =>
      turn('insert', { insertion: { markdown: 'First.', anchor_kind: 'end' } }),
    )
    mount(editor, { assistMessage, assistOutcome })
    await send('add a first line')
    await screen.findByRole('button', { name: 'Accept' })
    act(() => {
      editor.commands.insertContentAt(1, `${'word '.repeat(4000)}`)
    })
    await send('and one more')
    expect(await screen.findByText(/too long for Agnes to read in one go/)).toBeInTheDocument()
    expect(assistMessage).toHaveBeenCalledTimes(1)
    expect(assistOutcome).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Accept' })).toBeInTheDocument()
  })
})

function editTurn(operations: EditOperation[], id = 't-edit', reply = 'Fixed the spelling.') {
  return turn('edit', { turn_id: id, reply, edit: { operations } })
}

function paragraphs(
  count: number,
  change: (n: number) => string = (n) => `Paragraph ${n} is here.`,
) {
  return Array.from({ length: count }, (_x, n) => change(n)).join('\n\n') + '\n'
}

describe('edits to any part of the document', () => {
  it('shows every change with its before and after, labelled from the document, and applies all of it as one step', async () => {
    const editor = open(
      paragraphs(16, (n) => (n === 3 ? 'We must not ship.' : `Paragraph ${n} is here.`)),
    )
    const operations: EditOperation[] = Array.from({ length: 15 }, (_x, n) => ({
      kind: 'replace',
      block: n,
      markdown: n === 3 ? 'We must ship.' : `Paragraph ${n} is here, fixed.`,
    }))
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi.fn(async () => editTurn(operations))
    mount(editor, { assistMessage, assistOutcome })
    const original = JSON.stringify(editor.getJSON())
    await send('fix the typos everywhere')
    const accept = await screen.findByRole('button', { name: 'Accept all 15 changes' })
    const body = (assistMessage.mock.calls[0] as unknown[])[1] as { blocks: unknown[] }
    expect(body.blocks).toHaveLength(16)
    const list = screen.getByTestId('assistant-edit-changes')
    const row = within(list).getByRole('button', {
      name: /Change the paragraph “We must not ship\.”: remove “not”/,
    })
    expect(screen.queryByText('Fixed the spelling.')).toBeInTheDocument()
    await userEvent.click(row)
    const diff = within(list).getByTestId('assistant-edit-diff')
    expect(diff.querySelector('del')).toHaveTextContent('not')
    expect(diff.querySelector('ins')).toBeNull()
    await userEvent.click(accept)
    expect(serializeBody(editor)).toContain('We must ship.')
    expect(serializeBody(editor)).not.toContain('We must not ship.')
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't-edit', 'accepted', 0)
    act(() => {
      editor.commands.undo()
    })
    expect(JSON.stringify(editor.getJSON())).toBe(original)
  })

  it('refuses the accept when the document was edited while the proposal was open', async () => {
    const editor = open(paragraphs(3))
    const assistMessage = vi.fn(async () => editTurn([{ kind: 'delete', block: 1 }]))
    const { ctx, store } = storeCtx(editor, { assistMessage })
    store.sendRouted(ctx, { message: 'delete the middle one' })
    await waitFor(() => expect(store.get().phase).toBe('edit'))
    expect(store.get().canApply).toBe(true)
    act(() => {
      editor.commands.insertContentAt(1, 'Typed meanwhile. ')
    })
    const typed = JSON.stringify(editor.getJSON())
    expect(store.get().canApply).toBe(false)
    store.accept(ctx)
    expect(JSON.stringify(editor.getJSON())).toBe(typed)
    expect(store.get().applyNote).toMatch(/document changed/)
  })

  it('refuses the accept when the page switched between Document and Slides while Agnes worked', async () => {
    const editor = open(paragraphs(3))
    let mode = 'document'
    let frontMatter = ''
    const pending = deferred<unknown>()
    const assistMessage = vi.fn(() => pending.promise)
    const { ctx, store } = storeCtx(editor, { assistMessage })
    const live = {
      ...ctx,
      getMode: () => mode,
      getFrontMatter: () => frontMatter,
    } as unknown as EditorSlotContext
    store.sendRouted(live, { message: 'delete the middle one' })
    mode = 'slides'
    frontMatter = '---\nagnes:\n  mode: slides\n---\n\n'
    pending.resolve(editTurn([{ kind: 'delete', block: 1 }]))
    await waitFor(() => expect(store.get().phase).toBe('edit'))
    const original = JSON.stringify(editor.getJSON())
    store.accept(live)
    expect(JSON.stringify(editor.getJSON())).toBe(original)
    expect(store.get().canApply).toBe(false)
    expect(store.get().applyNote).toMatch(/document changed/)
  })

  it('refuses a proposal the editor cannot apply cleanly and reports it dismissed', async () => {
    const editor = open(paragraphs(3))
    const original = JSON.stringify(editor.getJSON())
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi.fn(async () =>
      editTurn([
        { kind: 'replace', block: 0, markdown: 'Fine.' },
        { kind: 'delete', block: 9 },
      ]),
    )
    mount(editor, { assistMessage, assistOutcome })
    await send('tidy everything')
    expect(await screen.findByText(/not there\. Nothing was changed/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Accept/ })).not.toBeInTheDocument()
    expect(JSON.stringify(editor.getJSON())).toBe(original)
    await waitFor(() => expect(assistOutcome).toHaveBeenCalledWith('wc', 't-edit', 'rejected', 0))
  })

  it('treats an edit answer as an edit while a summary is open and while a rewrite thread is open', async () => {
    const editor = open()
    const assistSummary = vi.fn(async () => ({
      turn_id: 's1',
      reply: 'Here.',
      summary: 'A long summary.',
      base_revision: 1,
      charged: 'settled' as const,
    }))
    const assistMessage = vi
      .fn()
      .mockImplementationOnce(async () => editTurn([{ kind: 'delete', block: 2 }], 't-e1'))
      .mockImplementationOnce(async () => rewriteTurn('A quick fox.'))
      .mockImplementation(async () => editTurn([{ kind: 'delete', block: 2 }], 't-e2'))
    const { ctx, store } = storeCtx(editor, { assistSummary, assistMessage })
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    store.sendRouted(ctx, { message: 'remove the last paragraph' })
    await waitFor(() => expect(store.get().phase).toBe('edit'))
    expect(store.get().edit?.rows).toHaveLength(1)
    expect(store.get().turnId).toBe('t-e1')
    store.reject(ctx)
    expect(store.get().phase).toBe('idle')

    select(editor, SENTENCE)
    store.sendRouted(ctx, { message: 'make it shorter' })
    await waitFor(() => expect(store.get().phase).toBe('proposal'))
    store.sendRouted(ctx, { message: 'actually remove the last paragraph' })
    await waitFor(() => expect(store.get().phase).toBe('edit'))
    expect(store.get().turnId).toBe('t-e2')
    expect(store.get().transcript.at(-1)?.kind).toBe('edit')
    expect(serializeBody(editor)).toContain('Second paragraph here.')
  })

  it('leaves the document alone when the edit is dismissed', async () => {
    const editor = open(paragraphs(3))
    const original = JSON.stringify(editor.getJSON())
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi.fn(async () => editTurn([{ kind: 'delete', block: 1 }]))
    mount(editor, { assistMessage, assistOutcome })
    await send('delete the middle one')
    await userEvent.click(await screen.findByRole('button', { name: 'Dismiss' }))
    expect(JSON.stringify(editor.getJSON())).toBe(original)
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't-edit', 'rejected', 0)
  })
})

describe('block edit fixes', () => {
  it('releases an open proposal only for a usable edit and reports the edit the editor refused', async () => {
    const editor = open(paragraphs(3))
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi
      .fn()
      .mockImplementationOnce(async () =>
        turn('insert', {
          turn_id: 't-insert',
          insertion: { markdown: 'Extra.', anchor_kind: 'end' },
        }),
      )
      .mockImplementationOnce(async () => editTurn([{ kind: 'delete', block: 9 }], 't-bad'))
      .mockImplementation(async () => editTurn([{ kind: 'delete', block: 1 }], 't-good'))
    const { ctx, store } = storeCtx(editor, { assistMessage, assistOutcome })
    store.sendRouted(ctx, { message: 'add a line' })
    await waitFor(() => expect(store.get().phase).toBe('insert'))
    store.sendRouted(ctx, { message: 'tidy everything' })
    await waitFor(() => expect(assistOutcome).toHaveBeenCalledWith('wc', 't-bad', 'rejected', 0))
    await waitFor(() => expect(store.get().phase).toBe('insert'))
    expect(store.get().turnId).toBe('t-insert')
    expect(assistOutcome).not.toHaveBeenCalledWith('wc', 't-insert', expect.anything(), 0)
    store.sendRouted(ctx, { message: 'delete the middle one' })
    await waitFor(() => expect(store.get().phase).toBe('edit'))
    await waitFor(() =>
      expect(assistOutcome).toHaveBeenCalledWith('wc', 't-insert', expect.anything(), 0),
    )
  })

  it('refuses a whole-document request over the outline cap before any model call, though the plain snapshot is small', async () => {
    const editor = open(`# Plan\n\n\`\`\`\n${'x'.repeat(16001)}\n\`\`\`\n\nShort.\n`)
    const assistMessage = vi.fn()
    mount(editor, { assistMessage })
    await send('fix the typos everywhere')
    expect(assistMessage).not.toHaveBeenCalled()
    expect(await screen.findByText(/too long for Agnes to read in one go/)).toBeInTheDocument()
  })

  it('describes a move after a replaced anchor by the replacement and from the nearest kept block', () => {
    const editor = open('Alpha\n\nBravo\n\nCharlie\n')
    const candidate = buildCandidate(
      editor.state.doc,
      [
        { kind: 'replace', block: 0, markdown: 'Alpha two' },
        { kind: 'move', block: 2, after: 0 },
        { kind: 'delete', block: 1 },
      ],
      { parse: blockParser(editor) },
    )
    expect(candidate.ok).toBe(true)
    if (!candidate.ok) return
    const move = candidate.rows[1]
    expect(move?.to).toBe('after the paragraph “Alpha two”')
    expect(move?.from).toBe('after the paragraph “Bravo”')
    expect(candidate.rows[0]?.added).toBe('Alpha two')
  })

  it('does not offer changes whose result the editor cannot keep, and reports them dismissed', async () => {
    const editor = open('- a\n- b\n\nBetween.\n\n- c\n- d\n')
    const original = JSON.stringify(editor.getJSON())
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi.fn(async () => editTurn([{ kind: 'delete', block: 1 }]))
    mount(editor, { assistMessage, assistOutcome })
    await send('delete the paragraph between the lists')
    expect(await screen.findByText(/Nothing was changed/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Accept/ })).not.toBeInTheDocument()
    expect(JSON.stringify(editor.getJSON())).toBe(original)
    await waitFor(() => expect(assistOutcome).toHaveBeenCalledWith('wc', 't-edit', 'rejected', 0))
  })

  it('scrolls a change into view without animation when the person prefers reduced motion', async () => {
    const editor = open(paragraphs(3))
    const scroll = vi.fn()
    HTMLElement.prototype.scrollIntoView = scroll
    window.matchMedia = vi
      .fn()
      .mockReturnValue({ matches: true }) as unknown as typeof window.matchMedia
    const assistMessage = vi.fn(async () => editTurn([{ kind: 'delete', block: 1 }]))
    const { ctx, store } = storeCtx(editor, { assistMessage })
    store.sendRouted(ctx, { message: 'delete the middle one' })
    await waitFor(() => expect(store.get().phase).toBe('edit'))
    focusEditBlock(editor, 1)
    expect(scroll).toHaveBeenCalledWith({ block: 'center', behavior: 'auto' })
  })
})

describe('block edit fixes, second round', () => {
  it('keeps the over-cap refusal while a summary is open', async () => {
    const editor = open(`# Plan\n\n\`\`\`\n${'x'.repeat(16001)}\n\`\`\`\n\nShort prose here.\n`)
    const assistSummary = vi.fn(async () => ({
      turn_id: 's1',
      reply: 'Here.',
      summary: 'A summary.',
      base_revision: 1,
      charged: 'settled' as const,
    }))
    const assistMessage = vi.fn()
    const { ctx, store } = storeCtx(editor, { assistSummary, assistMessage })
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    store.sendRouted(ctx, { message: 'fix typos everywhere' })
    expect(assistMessage).not.toHaveBeenCalled()
    expect(store.get().failure?.message).toMatch(/too long for Agnes to read in one go/)
  })

  it('says what changes in a collapsed title even above the word diff limit', () => {
    const before = `${'a '.repeat(1600)}must not ship`
    const after = `${'a '.repeat(1600)}must ship`
    const title = changeSummary(before, after)
    expect(title).toContain('must not ship')
    expect(title).toContain('must ship')
    expect(title).toContain('→')
  })

  it('shows a whitespace-only difference above the diff limit', () => {
    const before = `${'a '.repeat(1600)}now here ok`
    const after = `${'a '.repeat(1600)}nowhere ok`
    const title = changeSummary(before, after)
    expect(title).toContain('now here')
    expect(title).toContain('nowhere')
    expect(title).not.toBe('')
  })

  it('does not fade a block that only moves', () => {
    const editor = open(paragraphs(3))
    showEdit(editor, [{ kind: 'move', index: 1 }], [])
    const style = (editor.view.dom.children[1] as HTMLElement).getAttribute('style') ?? ''
    expect(style).toContain('--ds-surface-sunken')
    expect(style).not.toContain('opacity')
  })

  it('leaves the held proposal alone when the edit arrives for a document that changed meanwhile', async () => {
    const editor = open('Alpha\n\nBravo\n\nCharlie\n')
    const assistOutcome = vi.fn(async () => undefined)
    const pending = deferred<unknown>()
    const assistMessage = vi
      .fn()
      .mockImplementationOnce(async () =>
        turn('insert', {
          turn_id: 't-insert',
          insertion: { markdown: 'Extra.', anchor_kind: 'end' },
        }),
      )
      .mockImplementationOnce(() => pending.promise)
    const { ctx, store } = storeCtx(editor, { assistMessage, assistOutcome })
    store.sendRouted(ctx, { message: 'add a line' })
    await waitFor(() => expect(store.get().phase).toBe('insert'))
    store.sendRouted(ctx, { message: 'delete Bravo' })
    act(() => {
      editor.commands.insertContentAt(2, 'typed ')
    })
    pending.resolve(editTurn([{ kind: 'delete', block: 1 }], 't-stale'))
    await waitFor(() => expect(assistOutcome).toHaveBeenCalledWith('wc', 't-stale', 'rejected', 0))
    expect(store.get().phase).toBe('insert')
    expect(store.get().turnId).toBe('t-insert')
    expect(store.get().failure?.message).toMatch(/document changed/)
    expect(assistOutcome).not.toHaveBeenCalledWith('wc', 't-insert', expect.anything(), 0)
  })

  it('explains a refused edit on a selection request instead of showing its reply as done', async () => {
    const editor = open('- a\n- b\n\nBetween.\n\n- c\n- d\n')
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi.fn(async () =>
      editTurn([{ kind: 'delete', block: 1 }], 't-edit', 'Done.'),
    )
    mount(editor, { assistMessage, assistOutcome })
    select(editor, 'Between.')
    await send('delete this paragraph')
    expect(await screen.findByText(/Nothing was changed/)).toBeInTheDocument()
    expect(screen.queryByText('Done.')).not.toBeInTheDocument()
    expect(screen.getByText('Dismissed')).toBeInTheDocument()
    await waitFor(() => expect(assistOutcome).toHaveBeenCalledWith('wc', 't-edit', 'rejected', 0))
  })

  it('labels where a block moves from by the original document and where it goes by the candidate', () => {
    const editor = open('Alpha\n\nBravo\n\nCharlie\n')
    const candidate = buildCandidate(
      editor.state.doc,
      [
        { kind: 'replace', block: 1, markdown: 'Beta' },
        { kind: 'move', block: 2, after: 1 },
      ],
      { parse: blockParser(editor) },
    )
    expect(candidate.ok).toBe(true)
    if (!candidate.ok) return
    expect(candidate.rows[1]?.from).toBe('after the paragraph “Bravo”')
    expect(candidate.rows[1]?.to).toBe('after the paragraph “Beta”')
  })

  it('shows the content of a deleted block struck through', async () => {
    const editor = open('One\n\nTwo\n')
    const assistMessage = vi.fn(async () => editTurn([{ kind: 'delete', block: 1 }]))
    mount(editor, { assistMessage })
    await send('delete the second one')
    const removed = await screen.findByTestId('assistant-edit-removed')
    expect(removed.tagName).toBe('DEL')
    expect(removed).toHaveTextContent('Two')
  })
})

describe('block edits and an erased conversation', () => {
  it('never offers an edit made under a generation the delayed clear erased and reports it rejected once', async () => {
    const editor = open(paragraphs(3))
    const delayed = deferred<{ generation: number }>()
    const assistOutcome = vi.fn(async () => undefined)
    const assistMessage = vi.fn(async () => editTurn([{ kind: 'delete', block: 1 }]))
    const { ctx, store } = storeCtx(editor, {
      assistChat: vi.fn(async () => ({ generation: 4, turns: [] })),
      clearAssistChat: vi.fn(() => delayed.promise),
      assistMessage,
      assistOutcome,
    })
    store.loadChat(ctx)
    await waitFor(() => expect(store.get().chatStatus).toBe('ready'))
    const clearing = store.newConversation(ctx)
    store.sendRouted(ctx, { message: 'delete the middle one' })
    await waitFor(() => expect(assistMessage).toHaveBeenCalled())
    await waitFor(() => expect(store.get().phase).toBe('edit'))
    delayed.resolve({ generation: 5 })
    await clearing
    expect(store.get().phase).toBe('idle')
    const before = JSON.stringify(editor.getJSON())
    store.accept(ctx)
    expect(JSON.stringify(editor.getJSON())).toBe(before)
    await waitFor(() => expect(assistOutcome).toHaveBeenCalledWith('wc', 't-edit', 'rejected', 4))
    expect(assistOutcome).toHaveBeenCalledTimes(1)
  })
})

describe('block edits and Ask again on a saved request', () => {
  it('leaves an open edit open when a stored request is handed back to the composer', async () => {
    const editor = open(paragraphs(3))
    const assistOutcome = vi.fn(async () => undefined)
    const stored = {
      turn_id: 'old',
      kind: 'rewrite' as const,
      asked: 'make it friendlier',
      answered: 'Here.',
      proposal: 'Hello.',
      outcome: 'open' as const,
      created_at: '2026-10-27T10:00:00Z',
    }
    const assistMessage = vi.fn(async () => editTurn([{ kind: 'delete', block: 1 }], 't-edit'))
    const { ctx, store } = storeCtx(editor, {
      assistChat: vi.fn(async () => ({ generation: 0, turns: [stored] })),
      assistMessage,
      assistOutcome,
    })
    store.loadChat(ctx)
    await waitFor(() => expect(store.get().chatStatus).toBe('ready'))
    store.sendRouted(ctx, { message: 'delete the middle one' })
    await waitFor(() => expect(store.get().phase).toBe('edit'))
    expect(store.askFromHistory(0)).toBe('make it friendlier')
    expect(store.get().phase).toBe('edit')
    expect(store.get().canApply).toBe(true)
    expect(assistOutcome).not.toHaveBeenCalled()
    expect(assistMessage).toHaveBeenCalledTimes(1)
  })
})

describe('Try again after a failed answer', () => {
  it('sends the same typed question again', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () => {
      throw new Error('offline')
    })
    mount(editor, { assistMessage })
    await send('What does this cost?')
    const retry = await screen.findByRole('button', { name: 'Try again' })
    await userEvent.click(retry)
    await waitFor(() => expect(assistMessage).toHaveBeenCalledTimes(2))
    const asked = (call: unknown[]) => JSON.stringify(call[1])
    expect(asked(assistMessage.mock.calls[1] as unknown[])).toContain('What does this cost?')
  })

  it('never replays an earlier question when the new one fails before it is sent', async () => {
    const editor = open()
    let readiness = 'ready'
    const assistMessage = vi.fn(async () => {
      throw new Error('offline')
    })
    mount(editor, { assistMessage }, { getReadiness: () => readiness })
    await send('First question')
    await screen.findByRole('button', { name: 'Try again' })
    readiness = 'saving'
    await send('Second question')
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument(),
    )
    expect(assistMessage).toHaveBeenCalledTimes(1)
  })
})
