import { Editor } from '@tiptap/core'
import { TextSelection } from '@tiptap/pm/state'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { serializeBody } from '../document'
import { editorExtensions } from '../extensions'
import type { EditorSlotContext } from '../slots'
import { insertDiagram } from '../transaction'
import { diagramAnchor } from './diagram'
import { storeFor } from './store'
import { chatMocks } from './chatMocks'

const made: Editor[] = []

function removeParagraph(editor: Editor, needle: string) {
  let range: { from: number; to: number } | null = null
  editor.state.doc.forEach((node, offset) => {
    if (node.isTextblock && node.textContent.includes(needle)) {
      range = { from: offset, to: offset + node.nodeSize }
    }
  })
  if (range) editor.commands.deleteRange(range)
}

function open(markdown: string): Editor {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: markdown,
    contentType: 'markdown',
  })
  made.push(editor)
  return editor
}

const SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 300" width="760" height="300">' +
  '<text x="1" y="1">Kotel</text></svg>'
const FIGURE = `<figure class="agnes-diagram" data-agnes-diagram="1"><figcaption>Parní stroj</figcaption>${SVG}</figure>`

function turn(figure = FIGURE) {
  return {
    turn_id: 't1',
    reply: 'Drew it.',
    figure_html: figure,
    base_revision: 1,
    charged: 'settled' as const,
  }
}

function harness(editor: Editor, answer = turn(), options: { revision?: () => number } = {}) {
  const assistDiagram = vi.fn(async () => answer)
  const assistOutcome = vi.fn(async () => undefined)
  const ctx = {
    editor,
    workingCopyId: 'wc',
    getGeneration: () => 0,
    getReadiness: () => 'ready',
    getRevision: options.revision ?? (() => 1),
    getFrontMatter: () => '',
    insertDiagram: (position: number, figure: string) =>
      insertDiagram(editor, position, figure, editorExtensions),
    api: { assistDiagram, assistOutcome, ...chatMocks() },
  } as unknown as EditorSlotContext
  return { ctx, store: storeFor(editor), assistDiagram, assistOutcome }
}

function place(editor: Editor, at: number): void {
  editor.view.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, at)))
}

async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0))
}

afterEach(() => {
  while (made.length) made.pop()?.destroy()
})

describe('where the diagram goes', () => {
  it('goes after the top-level block holding the cursor, a list included', () => {
    const editor = open('# Plan\n\nFirst.\n\n- one\n- two\n\nLast.\n')
    let start = 0
    editor.state.doc.descendants((node, pos) => {
      if (node.isText && node.text === 'two') start = pos + 1
    })
    place(editor, start)
    const { ctx } = harness(editor)
    expect(ctx.insertDiagram(diagramAnchor(editor), FIGURE)).toBe('applied')
    const body = serializeBody(editor)
    expect(body.indexOf(FIGURE)).toBeGreaterThan(body.indexOf('- two'))
    expect(body.indexOf(FIGURE)).toBeLessThan(body.indexOf('Last.'))
  })

  it('goes at the end of the document when the editor was never used', () => {
    const editor = open('# Plan\n\nFirst.\n\nLast.\n')
    expect(diagramAnchor(editor)).toBe(editor.state.doc.content.size)
  })

  it('refuses a position inside a block and a figure that is not canonical', () => {
    const editor = open('# Plan\n\nFirst.\n')
    expect(insertDiagram(editor, 3, FIGURE, editorExtensions)).toBe('refused')
    const end = editor.state.doc.content.size
    expect(
      insertDiagram(
        editor,
        end,
        FIGURE.replace('<text', '<script>x</script><text'),
        editorExtensions,
      ),
    ).toBe('refused')
    expect(insertDiagram(editor, end, FIGURE.replace('Parní', '\n\nParní'), editorExtensions)).toBe(
      'refused',
    )
    expect(serializeBody(editor)).toBe('# Plan\n\nFirst.\n')
  })
})

describe('the anchor', () => {
  it('honours a caret deliberately placed at the very start of the first paragraph', () => {
    const editor = open('First.\n\nSecond.\n')
    place(editor, 1)
    const first = editor.state.doc.child(0).nodeSize
    expect(diagramAnchor(editor)).toBe(first)
  })

  it('keeps a paid proposal valid across edits elsewhere and follows the anchor', async () => {
    const editor = open('# Plan\n\nFirst.\n\nSecond.\n\nLast.\n')
    let at = 0
    editor.state.doc.descendants((node, pos) => {
      if (node.isText && node.text === 'First.') at = pos + 2
    })
    place(editor, at)
    const { ctx, store } = harness(editor)
    store.sendDiagram(ctx, { message: 'x' })
    editor.commands.insertContentAt(1, 'Intro ')
    await settle()
    editor.commands.insertContentAt(editor.state.doc.content.size - 1, ' more')
    expect(store.get().phase).toBe('diagram')
    expect(store.diagramLive(ctx)).toBe(true)
    store.accept(ctx)
    const body = serializeBody(editor)
    expect(body.indexOf(FIGURE)).toBeGreaterThan(body.indexOf('First.'))
    expect(body.indexOf(FIGURE)).toBeLessThan(body.indexOf('Second.'))
  })

  it('goes stale when the anchor paragraph itself is deleted', async () => {
    const editor = open('# Plan\n\nFirst.\n\nSecond.\n')
    let at = 0
    editor.state.doc.descendants((node, pos) => {
      if (node.isText && node.text === 'First.') at = pos + 2
    })
    place(editor, at)
    const { ctx, store } = harness(editor)
    store.sendDiagram(ctx, { message: 'x' })
    await settle()
    removeParagraph(editor, 'First.')
    expect(store.diagramLive(ctx)).toBe(false)
  })

  it('asks again with the same request and a fresh anchor', async () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store, assistDiagram } = harness(editor)
    store.sendDiagram(ctx, { message: 'schema' })
    await settle()
    editor.commands.insertContentAt(editor.state.doc.content.size - 1, ' more')
    store.askDiagramAgain(ctx)
    await settle()
    expect(assistDiagram).toHaveBeenCalledTimes(2)
    const [, second] = assistDiagram.mock.calls[1] as unknown as [string, { instruction: string }]
    expect(second.instruction).toBe('schema')
    expect(store.diagramLive(ctx)).toBe(true)
  })

  it('refuses a request over the instruction limit before asking', () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store, assistDiagram } = harness(editor)
    store.sendDiagram(ctx, { message: 'x'.repeat(501) })
    expect(store.get().phase).toBe('failed')
    expect(store.get().failure?.message).toContain('500')
    expect(assistDiagram).not.toHaveBeenCalled()
  })
})

describe('the anchor paragraph and the nearby text', () => {
  function textAt(editor: Editor, needle: string): number {
    let at = 0
    editor.state.doc.descendants((node, pos) => {
      if (node.isText && node.text === needle) at = pos
    })
    return at
  }

  it('stays valid when text is typed inside the anchor paragraph', async () => {
    const editor = open('# Plan\n\nFirst.\n\nSecond.\n')
    place(editor, textAt(editor, 'First.') + 2)
    const { ctx, store } = harness(editor)
    store.sendDiagram(ctx, { message: 'x' })
    await settle()
    editor.commands.insertContentAt(textAt(editor, 'First.') + 3, 'z')
    expect(store.diagramLive(ctx)).toBe(true)
  })

  it('stays valid when text is typed in the next paragraph and still lands after the anchor', async () => {
    const editor = open('# Plan\n\nFirst.\n\nSecond.\n')
    place(editor, textAt(editor, 'First.') + 2)
    const { ctx, store } = harness(editor)
    store.sendDiagram(ctx, { message: 'x' })
    await settle()
    editor.commands.insertContentAt(textAt(editor, 'Second.'), 'Very ')
    expect(store.diagramLive(ctx)).toBe(true)
    store.accept(ctx)
    const body = serializeBody(editor)
    expect(body.indexOf(FIGURE)).toBeGreaterThan(body.indexOf('First.'))
    expect(body.indexOf(FIGURE)).toBeLessThan(body.indexOf('Very Second.'))
  })

  it('stays valid when the paragraphs before and after the anchor are deleted', async () => {
    const editor = open('# Plan\n\nFirst.\n\nSecond.\n')
    place(editor, textAt(editor, 'First.') + 2)
    const { ctx, store } = harness(editor)
    store.sendDiagram(ctx, { message: 'x' })
    await settle()
    const heading = editor.state.doc.child(0).nodeSize
    editor.commands.deleteRange({ from: 0, to: heading })
    const size = editor.state.doc.content.size
    editor.commands.deleteRange({ from: size - editor.state.doc.lastChild!.nodeSize, to: size })
    expect(store.diagramLive(ctx)).toBe(true)
    store.accept(ctx)
    const body = serializeBody(editor)
    expect(body.indexOf(FIGURE)).toBeGreaterThan(body.indexOf('First.'))
    expect(body).not.toContain('Second.')
  })

  it('sends only prose as nearby text, also from lists and quotes', async () => {
    const editor = open(
      '- item one\n\n  ```\n  secret code\n  ```\n\n> quoted words\n>\n> ```\n> hidden code\n> ```\n\nMiddle with `inline secret` and https://private.example/t?k=1 here.\n\nTail.\n',
    )
    const { ctx, store, assistDiagram } = harness(editor)
    place(editor, textAt(editor, 'Tail.') + 1)
    store.sendDiagram(ctx, { message: 'x' })
    await settle()
    const [, body] = assistDiagram.mock.calls[0] as unknown as [
      string,
      { context_markdown: string },
    ]
    expect(body.context_markdown).toContain('item one')
    expect(body.context_markdown).toContain('quoted words')
    expect(body.context_markdown).not.toContain('secret code')
    expect(body.context_markdown).not.toContain('hidden code')
    expect(body.context_markdown).toContain('Middle with')
    expect(body.context_markdown).not.toContain('inline secret')
    expect(body.context_markdown).not.toContain('private.example')
  })
})

describe('the node view', () => {
  it('shows only the canonical figure as a picture and never rewrites the stored source', () => {
    const other = '<div>hello</div>'
    const markdown = `Intro.\n\n${FIGURE}\n\n${other}\n`
    const editor = open(markdown)
    const shown = editor.view.dom.querySelectorAll('[data-agnes-diagram]')
    expect(shown).toHaveLength(1)
    const figure = shown[0] as HTMLElement
    expect(figure.getAttribute('role')).toBe('figure')
    expect(figure.getAttribute('aria-label')).toBe('Parní stroj')
    expect(figure.tabIndex).toBe(0)
    const image = figure.querySelector('img') as HTMLImageElement
    expect(image.alt).toBe('Parní stroj')
    expect(image.src.startsWith('data:image/svg+xml')).toBe(true)
    expect(editor.view.dom.querySelectorAll('pre[data-opaque="html"]')).toHaveLength(1)
    expect(serializeBody(editor)).toBe(markdown)
  })

  it('keeps a figure with a script as source', () => {
    const bad = FIGURE.replace('<text', '<script>x</script><text')
    const editor = open(`${bad}\n`)
    expect(editor.view.dom.querySelector('[data-agnes-diagram]')).toBeNull()
    expect(editor.view.dom.querySelector('pre[data-opaque="html"]')).not.toBeNull()
    expect(serializeBody(editor)).toBe(`${bad}\n`)
  })
})

describe('replacing an open diagram', () => {
  it('reports the first drawing superseded only once the second one arrives', async () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store, assistDiagram, assistOutcome } = harness(editor)
    store.sendDiagram(ctx, { message: 'a locomotive' })
    await settle()
    expect(store.get().turnId).toBe('t1')
    let release!: (value: ReturnType<typeof turn>) => void
    assistDiagram.mockImplementationOnce(
      () =>
        new Promise<ReturnType<typeof turn>>((resolve) => {
          release = resolve
        }),
    )
    store.sendDiagram(ctx, { message: 'the same in blue' })
    await settle()
    expect(store.get().phase).toBe('pending')
    expect(assistOutcome).not.toHaveBeenCalled()
    release({ ...turn(), turn_id: 't2' })
    await settle()
    expect(store.get().turnId).toBe('t2')
    expect(assistOutcome).toHaveBeenCalledTimes(1)
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't1', 'superseded', 0)
    expect(store.get().transcript.map((entry) => entry.outcome)).toEqual(['superseded', 'open'])
  })

  it('keeps the first drawing actionable and reports nothing when the second one fails', async () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store, assistDiagram, assistOutcome } = harness(editor)
    store.sendDiagram(ctx, { message: 'a locomotive' })
    await settle()
    assistDiagram.mockRejectedValueOnce(new Error('boom'))
    store.sendDiagram(ctx, { message: 'the same in blue' })
    await settle()
    expect(store.get().phase).toBe('diagram')
    expect(store.get().canApply).toBe(true)
    expect(store.get().failure).not.toBeNull()
    expect(assistOutcome).not.toHaveBeenCalled()
    store.accept(ctx)
    expect(serializeBody(editor)).toContain(FIGURE)
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't1', 'accepted', 0)
  })

  it('keeps the first drawing and reports nothing when the follow-up is only a question', async () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store, assistDiagram, assistOutcome } = harness(editor)
    store.sendDiagram(ctx, { message: 'a locomotive' })
    await settle()
    assistDiagram.mockResolvedValueOnce({
      turn_id: 't2',
      reply: 'Which shade of blue?',
      figure_html: '',
      base_revision: 1,
      charged: 'settled' as const,
    })
    store.sendDiagram(ctx, { message: 'the same in blue' })
    await settle()
    expect(store.get().phase).toBe('diagram')
    expect(store.get().canApply).toBe(true)
    expect(store.get().answer).toBe('Which shade of blue?')
    expect(assistOutcome).not.toHaveBeenCalled()
    store.accept(ctx)
    expect(serializeBody(editor)).toContain(FIGURE)
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't1', 'accepted', 0)
  })
})

describe('the diagram proposal', () => {
  it('previews first, inserts once on accept, then reports the outcome', async () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store, assistDiagram, assistOutcome } = harness(editor)
    store.sendDiagram(ctx, { message: 'schema parniho stroje' })
    await settle()
    expect(store.get().phase).toBe('diagram')
    expect(store.get().diagram?.caption).toBe('Parní stroj')
    expect(assistDiagram).toHaveBeenCalledOnce()
    expect(serializeBody(editor)).toBe('# Plan\n\nFirst.\n')
    store.accept(ctx)
    store.accept(ctx)
    expect(serializeBody(editor)).toContain(FIGURE)
    expect(serializeBody(editor).split('agnes-diagram').length - 1).toBe(2)
    expect(assistOutcome).toHaveBeenCalledTimes(1)
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't1', 'accepted', 0)
    editor.commands.undo()
    expect(serializeBody(editor)).toBe('# Plan\n\nFirst.\n')
  })

  it('does not count an acceptance whose insertion was refused', async () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store, assistOutcome } = harness(editor)
    ctx.insertDiagram = () => 'refused'
    store.sendDiagram(ctx, { message: 'x' })
    await settle()
    store.accept(ctx)
    expect(assistOutcome).not.toHaveBeenCalled()
    expect(store.get().canApply).toBe(false)
  })

  it('refuses to insert after its anchor paragraph was deleted and says so', async () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store, assistOutcome } = harness(editor)
    store.sendDiagram(ctx, { message: 'x' })
    await settle()
    removeParagraph(editor, 'First.')
    expect(store.diagramLive(ctx)).toBe(false)
    store.accept(ctx)
    expect(serializeBody(editor)).not.toContain('agnes-diagram')
    expect(store.get().applyNote).toContain('changed')
    expect(assistOutcome).not.toHaveBeenCalled()
  })

  it('keeps an answer that arrives after its paragraph was deleted and marks it stale', async () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store } = harness(editor)
    store.sendDiagram(ctx, { message: 'x' })
    removeParagraph(editor, 'First.')
    await settle()
    expect(store.get().phase).toBe('diagram')
    expect(store.diagramLive(ctx)).toBe(false)
  })

  it('shows nothing when the figure fails the editor check', async () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store } = harness(editor, turn(FIGURE.replace('<text', '<script>x</script><text')))
    store.sendDiagram(ctx, { message: 'x' })
    await settle()
    expect(store.get().phase).toBe('failed')
    expect(store.get().diagram).toBeNull()
  })

  it('needs words or a selection and sends the selection as the source', async () => {
    const editor = open('# Plan\n\nFirst steam.\n')
    const { ctx, store, assistDiagram } = harness(editor)
    store.sendDiagram(ctx, { message: '  ' })
    expect(store.get().phase).toBe('failed')
    expect(assistDiagram).not.toHaveBeenCalled()
    const from = editor.state.doc.child(0).nodeSize + 1
    editor.view.dispatch(
      editor.state.tr.setSelection(TextSelection.create(editor.state.doc, from, from + 5)),
    )
    store.sendDiagram(ctx, { message: '' })
    await settle()
    expect(assistDiagram).toHaveBeenCalledOnce()
    const [, body] = assistDiagram.mock.calls[0] as unknown as [
      string,
      { selection_markdown?: string },
    ]
    expect(body.selection_markdown).toBe('First')
  })

  it('reject reports the outcome and clears the proposal', async () => {
    const editor = open('# Plan\n\nFirst.\n')
    const { ctx, store, assistOutcome } = harness(editor)
    store.sendDiagram(ctx, { message: 'x' })
    await settle()
    store.reject(ctx)
    expect(store.get().phase).toBe('idle')
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't1', 'rejected', 0)
  })
})
