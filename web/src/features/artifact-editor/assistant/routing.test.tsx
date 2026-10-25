import { Editor } from '@tiptap/core'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../api/errors'
import { serializeBody } from '../document'
import { editorExtensions } from '../extensions'
import type { EditorSlotContext } from '../slots'
import { applyRange, insertDiagram, insertMarkdown, type RangeChange } from '../transaction'
import { AssistantPanel } from './AssistantPanel'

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
  options: { routing?: boolean } = {},
) {
  const ctx = {
    editor,
    workingCopyId: 'wc',
    getGeneration: () => 0,
    getReadiness: () => 'ready',
    getRevision: () => 1,
    applyRange: (change: RangeChange) => applyRange(editor, change, editorExtensions),
    insertDiagram: (position: number, figure: string) =>
      insertDiagram(editor, position, figure, editorExtensions),
    insertMarkdown: (position: number, markdown: string) =>
      insertMarkdown(editor, position, markdown, editorExtensions),
    api: { assistOutcome: vi.fn(async () => undefined), ...api },
  } as unknown as EditorSlotContext
  return render(
    <AssistantPanel context={ctx} configured diagrams routing={options.routing ?? true} />,
  )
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
    expect((body.document_snapshot as { markdown: string }).markdown).toContain('quick brown fox')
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

  it('turns a rewrite into the proposal card and lets a follow-up use the selection thread', async () => {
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
    await userEvent.type(screen.getByRole('textbox'), 'even shorter')
    await userEvent.click(screen.getByRole('button', { name: 'Send' }))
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

  it('goes stale with Ask again when the anchor paragraph is edited before Accept', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () =>
      turn('insert', { insertion: { markdown: 'A short intro.', anchor_kind: 'after_cursor' } }),
    )
    mount(editor, { assistMessage })
    cursorIn(editor, 'quick')
    await send('add a short intro')
    await screen.findByRole('button', { name: 'Accept' })
    act(() => {
      editor.commands.insertContentAt(editor.state.selection.from, 'very ')
    })
    expect(screen.queryByRole('button', { name: 'Accept' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Ask again' }))
    expect(assistMessage).toHaveBeenCalledTimes(2)
  })

  it('keeps the specific refusal of an invalid selection and the draft, and sends nothing', async () => {
    const editor = open('# Plan\n\n| a | b |\n| - | - |\n| 1 | 2 |\n\nAfter the table.\n')
    const assistMessage = vi.fn()
    mount(editor, { assistMessage })
    act(() => {
      editor.commands.setTextSelection({ from: 2, to: editor.state.doc.content.size - 2 })
    })
    await send('tighten this')
    expect(assistMessage).not.toHaveBeenCalled()
    expect(await screen.findAllByText(/does not work on tables/i)).not.toHaveLength(0)
    expect(screen.getByRole('textbox')).toHaveValue('tighten this')
  })

  it('keeps the draft when the server refuses the request', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () => {
      throw new ApiError('nope', 404, [], { error: 'artifact_editor_message_routing_disabled' })
    })
    mount(editor, { assistMessage })
    await send('add a short intro')
    await waitFor(() => expect(assistMessage).toHaveBeenCalled())
    expect(screen.getByRole('textbox')).toHaveValue('add a short intro')
  })

  it('shows a reply as an Agnes bubble', async () => {
    const editor = open()
    const assistMessage = vi.fn(async () => turn('reply'))
    mount(editor, { assistMessage })
    await send('what is this about?')
    expect(await screen.findByText('Reply for reply.')).toBeInTheDocument()
  })
})

describe('with message routing off', () => {
  it('keeps Send disabled with a visible reason once something is typed', async () => {
    const editor = open()
    mount(editor, { assistMessage: vi.fn() }, { routing: false })
    await userEvent.type(screen.getByRole('textbox'), 'add a short intro')
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    expect(screen.getByText('Select text in the document, then send this.')).toBeInTheDocument()
    expect(screen.queryByText('Select text in the document to send this.')).not.toBeInTheDocument()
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
    mount(editor, { assist }, { routing: false })
    select(editor, 'The quick brown fox jumps over the lazy dog.')
    await userEvent.type(screen.getByRole('textbox'), 'make a section')
    await userEvent.click(screen.getByRole('button', { name: 'Send' }))
    const insert = await screen.findByRole('button', { name: 'Insert below the selection' })
    expect(screen.getByRole('button', { name: 'Copy text' })).toBeInTheDocument()
    await userEvent.click(insert)
    const text = serializeBody(editor)
    expect(text).toContain('The quick brown fox jumps over the lazy dog.')
    expect(text.indexOf('Rain falls.')).toBeGreaterThan(text.indexOf('lazy dog.'))
    expect(text.indexOf('Rain falls.')).toBeLessThan(text.indexOf('Second paragraph'))
  })
})
