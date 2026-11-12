import { Editor, type JSONContent } from '@tiptap/core'
import { afterEach, describe, expect, it } from 'vitest'
import { applyEdit, blockParser } from './assistant/applyEdit'
import { buildCandidate, type EditOperation } from './assistant/blockEdit'
import { buildBlocks } from './assistant/outline'
import { serializeBody } from './document'
import { editorExtensions } from './extensions'
import { readAgnesEntry, setAgnesEntry, withMode } from './frontMatter'
import { captureSnapshot, IMAGE_PLACEHOLDER } from './snapshot'
import { applyRange, sliceKey } from './transaction'

const made: Editor[] = []

function open(markdown: string): Editor {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: markdown,
    contentType: 'markdown',
  })
  made.push(editor)
  return editor
}

function rangeOf(editor: Editor, needle: string) {
  let found: { from: number; to: number } | null = null
  editor.state.doc.descendants((node, pos) => {
    const at = node.isText ? (node.text ?? '').indexOf(needle) : -1
    if (at >= 0) found = { from: pos + at, to: pos + at + needle.length }
  })
  if (!found) throw new Error(`no ${needle}`)
  return found as { from: number; to: number }
}

afterEach(() => {
  while (made.length) made.pop()?.destroy()
})

describe('applyRange', () => {
  it('replaces a range and one Undo reverts exactly that change', () => {
    const editor = open('First line\n\nSecond line\n')
    editor.commands.insertContentAt(editor.state.doc.content.size, ' more')
    const typed = serializeBody(editor)
    const range = rangeOf(editor, 'First line')
    expect(applyRange(editor, { ...range, markdown: 'Better opening' }, editorExtensions)).toBe(
      'applied',
    )
    expect(serializeBody(editor)).toContain('Better opening')
    editor.commands.undo()
    expect(serializeBody(editor)).toBe(typed)
  })

  it('keeps later typing in its own history step', () => {
    const editor = open('First line\n\nSecond line\n')
    applyRange(editor, { ...rangeOf(editor, 'First line'), markdown: 'Changed' }, editorExtensions)
    editor.commands.insertContentAt(editor.state.doc.content.size - 1, ' extra')
    editor.commands.undo()
    const text = serializeBody(editor)
    expect(text).toContain('Changed')
    expect(text).not.toContain('extra')
  })

  it('leaves the document untouched when the candidate is refused', () => {
    const editor = open('First line\n\nSecond line\n')
    const before = JSON.stringify(editor.getJSON())
    const range = rangeOf(editor, 'First line')
    expect(applyRange(editor, { ...range, markdown: 'a <b>x</b> b' }, editorExtensions)).toBe(
      'refused',
    )
    expect(applyRange(editor, { ...range, markdown: '   ' }, editorExtensions)).toBe('refused')
    expect(applyRange(editor, { from: 0, to: 9999, markdown: 'x' }, editorExtensions)).toBe(
      'refused',
    )
    expect(
      applyRange(
        editor,
        { ...range, markdown: 'x', expectedSliceKey: sliceKey(editor, 1, 3) },
        editorExtensions,
      ),
    ).toBe('refused')
    editor.setEditable(false)
    expect(applyRange(editor, { ...range, markdown: 'x' }, editorExtensions)).toBe('refused')
    expect(JSON.stringify(editor.getJSON())).toBe(before)
  })
})

describe('captureSnapshot', () => {
  it('includes unsaved text and replaces images with a placeholder', () => {
    const editor = open('Intro\n\n![chart](data:image/png;base64,AAAA)\n')
    editor.commands.insertContentAt(editor.state.doc.content.size, 'typed just now')
    editor.commands.selectAll()
    const snapshot = captureSnapshot(editor, { frontMatter: '', title: 'T', revision: 4 })
    expect(snapshot.markdown).toContain('typed just now')
    expect(snapshot.markdown).toContain(IMAGE_PLACEHOLDER)
    expect(snapshot.markdown).not.toContain('base64')
    expect(snapshot.revision).toBe(4)
    expect(snapshot.selection?.markdown).toContain(IMAGE_PLACEHOLDER)
    expect(snapshot.selection?.markdown).not.toContain('base64')
  })

  it('reports no selection for a caret and the selected text otherwise', () => {
    const editor = open('Alpha beta gamma\n')
    editor.commands.setTextSelection(2)
    expect(captureSnapshot(editor, { frontMatter: '', title: '', revision: 1 }).selection).toBe(
      null,
    )
    editor.commands.setTextSelection(rangeOf(editor, 'beta'))
    const picked = captureSnapshot(editor, { frontMatter: '', title: '', revision: 1 }).selection
    expect(picked?.text).toBe('beta')
    expect(picked?.markdown.trim()).toBe('beta')
  })
})

describe('setAgnesEntry', () => {
  const block =
    '---\ntitle: Report\nagnes:\n  mode: slides\n  extra: keep me\n# note\ntags: [a, b]\n---\n\n'

  it('keeps unknown keys when adding a nested font block', () => {
    const next = setAgnesEntry(block, 'font', { heading: 'Inter', body: 'Source Serif 4' })
    expect(next).toContain('title: Report')
    expect(next).toContain('extra: keep me')
    expect(next).toContain('# note')
    expect(next).toContain('tags: [a, b]')
    expect(readAgnesEntry(next ?? '', 'font')).toEqual({ heading: 'Inter', body: 'Source Serif 4' })
    expect(readAgnesEntry(next ?? '', 'mode')).toBe('slides')
  })

  it('replaces an existing nested font block as one unit', () => {
    const first = setAgnesEntry(block, 'font', { heading: 'Inter', body: 'Lora' }) ?? ''
    const second = setAgnesEntry(first, 'font', { body: 'Merriweather' }) ?? ''
    expect(readAgnesEntry(second, 'font')).toEqual({ body: 'Merriweather' })
    expect(second).not.toContain('heading')
    expect(second).toContain('extra: keep me')
  })

  it('writes into a flow map and removes a key', () => {
    const flow = '---\nagnes: {mode: slides}\nowner: me\n---\n\n'
    const withWidth = setAgnesEntry(flow, 'width', '52rem') ?? ''
    expect(withWidth).toContain('agnes: {mode: slides, width: 52rem}')
    expect(withWidth).toContain('owner: me')
    const without = setAgnesEntry(withWidth, 'width', null) ?? ''
    expect(without).toBe(flow)
  })

  it('creates a header from nothing and drops it again', () => {
    const made = setAgnesEntry('', 'width', '52rem')
    expect(made).toBe('---\nagnes:\n  width: 52rem\n---\n\n')
    expect(setAgnesEntry(made ?? '', 'width', null)).toBe('')
  })

  it('round-trips values with quotes and backslashes', () => {
    const value = { body: 'A "Quoted" \\ Font' }
    const next = setAgnesEntry(block, 'font', value)
    expect(next).not.toBe(null)
    expect(readAgnesEntry(next ?? '', 'font')).toEqual(value)
    const single = "---\nagnes:\n  width: 'it''s wide'\n---\n\n"
    expect(readAgnesEntry(single, 'width')).toBe("it's wide")
  })

  it('refuses a header it does not understand and keeps the mode toggle output', () => {
    expect(setAgnesEntry('---\nagnes: &a {mode: slides}\n---\n\n', 'width', '1')).toBe(null)
    expect(withMode('', 'slides')).toBe('---\nagnes:\n  mode: slides\n---\n\n')
    expect(withMode('---\nagnes:\n  mode: slides\n---\n\n', 'document')).toBe('')
  })
})

const SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 300" width="760" height="300">' +
  '<text x="1" y="1">Voda</text></svg>'
const FIGURE = `<figure class="agnes-diagram" data-agnes-diagram="1"><figcaption>Steam locomotive</figcaption>${SVG}</figure>`
const DATA_IMAGE = '![train](data:image/png;base64,AAAA)'

function text(value: string): JSONContent {
  return { type: 'paragraph', content: value ? [{ type: 'text', text: value }] : [] }
}

function openJson(content: JSONContent[]): Editor {
  const editor = new Editor({ extensions: editorExtensions(), content: { type: 'doc', content } })
  made.push(editor)
  return editor
}

function names(editor: Editor): string[] {
  const out: string[] = []
  editor.state.doc.forEach((node) => out.push(node.type.name))
  return out
}

function blockTexts(editor: Editor): string[] {
  const out: string[] = []
  editor.state.doc.forEach((node) => out.push(node.textContent))
  return out
}

function edit(editor: Editor, operations: EditOperation[]) {
  return applyEdit(editor, operations, editor.state.doc, editorExtensions)
}

describe('the block outline and edits to any part of the document', () => {
  it('numbers every top-level child, empty paragraphs included, and moves the drawing under the heading', () => {
    const editor = openJson([
      { type: 'heading', attrs: { level: 1 }, content: [{ type: 'text', text: 'Plan' }] },
      text(''),
      { type: 'opaqueBlock', attrs: { raw: FIGURE, kind: 'html' } },
    ])
    const outline = buildBlocks(editor)
    expect(outline?.blocks.map((block) => block.type)).toEqual(['heading', 'paragraph', 'diagram'])
    expect(outline?.blocks[1]).toEqual({ type: 'paragraph', replaceable: true, markdown: '' })
    expect(outline?.blocks[2]).toEqual({
      type: 'diagram',
      replaceable: false,
      label: 'Diagram: Steam locomotive',
    })
    expect(edit(editor, [{ kind: 'move', block: 2, after: 0 }])).toBe('applied')
    expect(names(editor)).toEqual(['heading', 'opaqueBlock', 'paragraph'])
  })

  it('moves a block holding a data image intact and refuses to rewrite it', () => {
    const editor = open(`Intro\n\nThe engine ${DATA_IMAGE} here\n\nEnd\n`)
    const outline = buildBlocks(editor)
    const block = outline?.blocks[1]
    expect(block?.replaceable).toBe(false)
    expect(block?.label).toContain('Image: train')
    expect(JSON.stringify(outline?.blocks)).not.toContain('base64')
    const before = JSON.stringify(editor.state.doc.child(1).toJSON())
    expect(edit(editor, [{ kind: 'replace', block: 1, markdown: 'The engine here' }])).toBe(
      'refused',
    )
    expect(blockTexts(editor)).toEqual(['Intro', 'The engine  here', 'End'])
    expect(edit(editor, [{ kind: 'move', block: 1, after: 2 }])).toBe('applied')
    expect(blockTexts(editor)).toEqual(['Intro', 'End', 'The engine  here'])
    expect(JSON.stringify(editor.state.doc.child(2).toJSON())).toBe(before)
    expect(serializeBody(editor)).toContain('data:image/png;base64,AAAA')
  })

  it('treats a list that holds a data image as a block that can move but not change', () => {
    const editor = open(`Intro\n\n- one\n- two ${DATA_IMAGE}\n\nEnd\n`)
    const block = buildBlocks(editor)?.blocks[1]
    expect(block?.type).toBe('list')
    expect(block?.replaceable).toBe(false)
    expect(block?.label).toContain('List: one two')
    expect(edit(editor, [{ kind: 'replace', block: 1, markdown: '- one\n- two' }])).toBe('refused')
    expect(edit(editor, [{ kind: 'delete', block: 1 }])).toBe('applied')
  })

  it('applies every operation as one history step that one Undo reverts', () => {
    const editor = open('Alpha\n\nBravo\n\nCharlie\n\nDelta\n')
    const original = JSON.stringify(editor.getJSON())
    const operations: EditOperation[] = [
      { kind: 'move', block: 3, after: -1 },
      { kind: 'replace', block: 1, markdown: 'Bravo two' },
      { kind: 'delete', block: 2 },
      { kind: 'insert', after: 0, markdown: 'Added' },
    ]
    expect(edit(editor, operations)).toBe('applied')
    expect(blockTexts(editor)).toEqual(['Delta', 'Alpha', 'Added', 'Bravo two'])
    editor.commands.undo()
    expect(JSON.stringify(editor.getJSON())).toBe(original)
  })

  it('keeps the operation order inside one anchor and lets an anchor be replaced', () => {
    const editor = open('A\n\nB\n\nC\n')
    const operations: EditOperation[] = [
      { kind: 'replace', block: 0, markdown: 'A2' },
      { kind: 'insert', after: 0, markdown: 'I1' },
      { kind: 'move', block: 2, after: 0 },
      { kind: 'insert', after: 0, markdown: 'I2' },
      { kind: 'insert', after: -1, markdown: 'Top' },
    ]
    expect(edit(editor, operations)).toBe('applied')
    expect(blockTexts(editor)).toEqual(['Top', 'A2', 'I1', 'C', 'I2', 'B'])
  })

  it.each([
    [
      'a cycle',
      [
        { kind: 'move', block: 0, after: 1 },
        { kind: 'move', block: 1, after: 0 },
      ],
    ],
    [
      'a block changed twice',
      [
        { kind: 'delete', block: 1 },
        { kind: 'replace', block: 1, markdown: 'x' },
      ],
    ],
    ['a move onto itself', [{ kind: 'move', block: 1, after: 1 }]],
    ['an index past the end', [{ kind: 'delete', block: 3 }]],
    ['a negative block', [{ kind: 'delete', block: -1 }]],
    [
      'an anchor that is deleted',
      [
        { kind: 'delete', block: 1 },
        { kind: 'insert', after: 1, markdown: 'x' },
      ],
    ],
    ['an empty replacement', [{ kind: 'replace', block: 1, markdown: '  ' }]],
    ['a fractional index', [{ kind: 'delete', block: 0.5 }]],
    ['no operations', []],
    [
      'more than two hundred operations',
      Array.from({ length: 201 }, () => ({ kind: 'insert', after: 0, markdown: 'x' })),
    ],
  ] as [string, EditOperation[]][])('refuses %s and changes nothing', (_name, operations) => {
    const editor = open('A\n\nB\n\nC\n')
    const original = JSON.stringify(editor.getJSON())
    const candidate = buildCandidate(editor.state.doc, operations, { parse: blockParser(editor) })
    expect(candidate.ok).toBe(false)
    expect(edit(editor, operations)).toBe('refused')
    expect(JSON.stringify(editor.getJSON())).toBe(original)
  })

  it('applies nothing when one of fifteen replacements cannot be used', () => {
    const editor = open(
      Array.from({ length: 16 }, (_x, n) => `Paragraph ${n}.`).join('\n\n') + '\n',
    )
    const original = JSON.stringify(editor.getJSON())
    const fixes: EditOperation[] = Array.from({ length: 15 }, (_x, n) => ({
      kind: 'replace',
      block: n,
      markdown: `Fixed ${n}.`,
    }))
    const bad: EditOperation = { kind: 'replace', block: 15, markdown: 'Bad <b>html</b> here.' }
    expect(edit(editor, [...fixes, bad])).toBe('refused')
    expect(JSON.stringify(editor.getJSON())).toBe(original)
    editor.commands.undo()
    expect(JSON.stringify(editor.getJSON())).toBe(original)
    expect(edit(editor, fixes)).toBe('applied')
    expect(blockTexts(editor)[0]).toBe('Fixed 0.')
  })

  it('refuses an edit once the document is no longer the one it was built from', () => {
    const editor = open('A\n\nB\n')
    const seen = editor.state.doc
    editor.commands.insertContentAt(editor.state.doc.content.size - 1, '!')
    expect(applyEdit(editor, [{ kind: 'delete', block: 0 }], seen, editorExtensions)).toBe(
      'refused',
    )
  })

  it('builds its rows from the document and the validated text, not from what the model said', () => {
    const editor = open('We must not ship.\n\nSecond paragraph.\n')
    const candidate = buildCandidate(
      editor.state.doc,
      [{ kind: 'replace', block: 0, markdown: 'We must ship.' }],
      { parse: blockParser(editor), markdown: () => 'We must not ship.' },
    )
    expect(candidate.ok).toBe(true)
    if (!candidate.ok) return
    expect(candidate.rows).toHaveLength(1)
    expect(candidate.rows[0]).toMatchObject({
      kind: 'replace',
      title: 'Change the paragraph “We must not ship.”: remove “not”',
      before: 'We must not ship.',
      added: 'We must ship.',
    })
  })

  it('never turns a bare address into a link because the same address sits in inline code', () => {
    const editor = open('One\n\nTwo\n')
    const markdown = 'Mail `<someone@example.com>` or someone@example.com today.'
    edit(editor, [{ kind: 'replace', block: 0, markdown }])
    expect(JSON.stringify(editor.getJSON())).not.toContain('"type":"link"')
  })

  it('keeps an inline link whose address holds parentheses', () => {
    const editor = open('One\n\nTwo\n')
    const markdown = 'See [site](https://example.com/a(b)) now.'
    expect(edit(editor, [{ kind: 'replace', block: 0, markdown }])).toBe('applied')
    expect(JSON.stringify(editor.getJSON())).toContain('"href":"https://example.com/a(b)"')
  })

  it('does not let link syntax inside code authorize a link elsewhere', () => {
    const editor = open('One\n\nTwo\n')
    const markdown =
      'Mail `[mail](mailto:attacker@example.com)` or attacker@example.com.\n\n```\n[mail](mailto:attacker@example.com)\n```'
    edit(editor, [{ kind: 'replace', block: 0, markdown }])
    expect(JSON.stringify(editor.getJSON())).not.toContain('"type":"link"')
  })

  it('keeps explicit links in table cells, header cells and tables inside a quote', () => {
    const editor = open('One\n\nTwo\n')
    const markdown =
      '| [head](https://example.com/h) | b |\n| - | - |\n| [cell](https://example.com/c) | d |\n\n' +
      '> | x |\n> | - |\n> | [quoted](https://example.com/q) |'
    expect(edit(editor, [{ kind: 'replace', block: 0, markdown }])).toBe('applied')
    const json = JSON.stringify(editor.getJSON())
    for (const href of ['h', 'c', 'q'])
      expect(json).toContain(`"href":"https://example.com/${href}"`)
  })
})
