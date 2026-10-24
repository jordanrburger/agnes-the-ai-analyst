import { Editor } from '@tiptap/core'
import { afterEach, describe, expect, it } from 'vitest'
import { serializeBody } from '../document'
import { editorExtensions } from '../extensions'
import type { EditorSlotContext } from '../slots'
import { applyRange, type RangeChange } from '../transaction'
import { acceptTarget, beginTarget, currentTarget, fillTarget } from './proposal'
import { commentRange, commentTarget, readRange, readSelection } from './selection'

const made: Editor[] = []
let generation = 0

function open(markdown: string): Editor {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: markdown,
    contentType: 'markdown',
  })
  made.push(editor)
  return editor
}

function context(editor: Editor): EditorSlotContext {
  return {
    editor,
    getGeneration: () => generation,
    getReadiness: () => 'ready',
    applyRange: (change: RangeChange) => applyRange(editor, change, editorExtensions),
  } as unknown as EditorSlotContext
}

function select(editor: Editor, needle: string) {
  let found: { from: number; to: number } | null = null
  editor.state.doc.descendants((node, pos) => {
    const at = node.isText ? (node.text ?? '').indexOf(needle) : -1
    if (at >= 0) found = { from: pos + at, to: pos + at + needle.length }
  })
  if (!found) throw new Error(`no ${needle}`)
  const range = found as { from: number; to: number }
  editor.commands.setTextSelection(range)
  return range
}

function propose(editor: Editor, needle: string, markdown: string) {
  select(editor, needle)
  const reading = readSelection(editor)
  if (!reading.ok) throw new Error(reading.reason)
  beginTarget(context(editor), { id: 'r1', kind: reading.kind, from: reading.from, to: reading.to })
  fillTarget(editor, 'r1', markdown)
  return reading
}

afterEach(() => {
  generation = 0
  while (made.length) made.pop()?.destroy()
})

describe('accepting a proposal', () => {
  it('replaces the selected words as one step that one Undo brings back', () => {
    const editor = open('# Plan\n\nThe quick brown fox jumps.\n')
    const before = serializeBody(editor)
    const reading = propose(editor, 'quick brown fox', 'speedy fox')
    expect(reading.ok && reading.markdown).toBe('quick brown fox')
    expect(acceptTarget(context(editor), 'r1')).toBe('applied')
    expect(serializeBody(editor)).toContain('The speedy fox jumps.')
    expect(currentTarget(editor)).toBeNull()
    editor.commands.undo()
    expect(serializeBody(editor)).toBe(before)
  })

  it('keeps the spaces around the selected words outside the replaced range', () => {
    const editor = open('The quick brown fox.\n')
    propose(editor, 'quick ', 'speedy')
    expect(acceptTarget(context(editor), 'r1')).toBe('applied')
    expect(serializeBody(editor)).toContain('The speedy brown fox.')
  })

  it('follows edits made before the text but refuses edits inside it, new marks and reloads', () => {
    const editor = open('Intro\n\nThe quick brown fox jumps.\n')
    propose(editor, 'quick brown fox', 'speedy fox')
    editor.commands.insertContentAt(1, 'Well, ')
    expect(acceptTarget(context(editor), 'r1')).toBe('applied')
    expect(serializeBody(editor)).toContain('The speedy fox jumps.')

    const inside = open('The quick brown fox jumps.\n')
    const range = select(inside, 'quick brown fox')
    propose(inside, 'quick brown fox', 'speedy fox')
    inside.commands.insertContentAt(range.from + 3, 'X')
    const typed = serializeBody(inside)
    expect(currentTarget(inside)?.valid).toBe(false)
    expect(acceptTarget(context(inside), 'r1')).toBe('refused')
    expect(serializeBody(inside)).toBe(typed)

    const marked = open('The quick brown fox jumps.\n')
    propose(marked, 'quick brown fox', 'speedy fox')
    marked.commands.setTextSelection(select(marked, 'quick brown fox'))
    marked.commands.toggleBold()
    expect(acceptTarget(context(marked), 'r1')).toBe('refused')

    const reloaded = open('The quick brown fox jumps.\n')
    propose(reloaded, 'quick brown fox', 'speedy fox')
    generation += 1
    expect(acceptTarget(context(reloaded), 'r1')).toBe('refused')
    expect(serializeBody(reloaded)).toContain('quick brown fox')
  })

  it('refuses a proposal that would change the structure of an inline selection', () => {
    const editor = open('The quick brown fox jumps.\n')
    propose(editor, 'quick brown fox', '# speedy\n\nfox')
    expect(acceptTarget(context(editor), 'r1')).toBe('refused')
    expect(serializeBody(editor)).toContain('quick brown fox')
  })
})

describe('what can be selected', () => {
  it('needs text in one paragraph or whole paragraphs and no images, tables or code', () => {
    const editor = open(
      'One two three.\n\nFour five six.\n\n| a | b |\n| - | - |\n| 1 | 2 |\n\n![x](data:image/png;base64,AAAA)\n',
    )
    expect(readSelection(editor).ok).toBe(false)
    select(editor, 'two')
    expect(readSelection(editor).ok).toBe(true)
    editor.commands.setTextSelection({ from: 1, to: editor.state.doc.child(0).nodeSize - 1 })
    expect(readSelection(editor)).toMatchObject({ ok: true, kind: 'inline' })
    const first = editor.state.doc.child(0).nodeSize
    editor.commands.setTextSelection({
      from: 1,
      to: first + editor.state.doc.child(1).nodeSize - 1,
    })
    expect(readSelection(editor)).toMatchObject({ ok: true, kind: 'blocks' })
    editor.commands.setTextSelection({ from: 3, to: first + 4 })
    expect(readSelection(editor).ok).toBe(false)
    select(editor, 'a')
    expect(readSelection(editor).ok).toBe(false)
    editor.commands.selectAll()
    expect(readSelection(editor).ok).toBe(false)
  })
})

describe('a commented passage as the target', () => {
  it('replaces exactly the quoted words as one step that one Undo brings back', () => {
    const editor = open('# Plan\n\nThe quick brown fox jumps.\n')
    const before = serializeBody(editor)
    const range = commentRange(editor, { exact: 'quick brown fox' })
    if (!range.ok) throw new Error(range.reason)
    const reading = readRange(editor, range.from, range.to)
    if (!reading.ok) throw new Error(reading.reason)
    expect(reading).toMatchObject({ kind: 'inline', markdown: 'quick brown fox' })
    beginTarget(context(editor), {
      id: 'c1',
      kind: reading.kind,
      from: reading.from,
      to: reading.to,
    })
    fillTarget(editor, 'c1', 'speedy fox')
    expect(acceptTarget(context(editor), 'c1')).toBe('applied')
    expect(serializeBody(editor)).toContain('The speedy fox jumps.')
    editor.commands.undo()
    expect(serializeBody(editor)).toBe(before)
  })

  it('widens a quote across paragraphs to whole blocks and refuses text that moved or sits nested', () => {
    const editor = open('One two three.\n\nFour five six.\n\n- item one\n- item two\n')
    const across = commentRange(editor, { exact: 'two three. Four five' })
    expect(across.ok && readRange(editor, across.from, across.to)).toMatchObject({
      ok: true,
      kind: 'blocks',
      markdown: 'One two three.\n\nFour five six.',
    })
    expect(commentRange(editor, { exact: 'gone entirely' }).ok).toBe(false)
    expect(commentRange(editor, { exact: 'item one item two' }).ok).toBe(false)
  })

  it('falls back to a valid selection when the quote moved, and says so when there is none', () => {
    const editor = open('One two three.\n\nFour five six.\n')
    const moved = { exact: 'gone entirely' }
    expect(commentTarget(editor, moved)).toMatchObject({ ok: false })
    select(editor, 'five')
    expect(commentTarget(editor, moved)).toEqual({ ok: true, range: null })
    expect(commentTarget(editor, { exact: 'One two' })).toMatchObject({
      ok: true,
      range: { from: expect.any(Number) },
    })
    editor.commands.setTextSelection(1)
    expect(commentTarget(editor, null)).toMatchObject({ ok: false })
  })

  it('treats a quote inside one list item like the same words selected by hand', () => {
    const editor = open('- item one\n- item two\n')
    const range = commentRange(editor, { exact: 'item two' })
    if (!range.ok) throw new Error(range.reason)
    const quoted = readRange(editor, range.from, range.to)
    select(editor, 'item two')
    expect(quoted.ok).toBe(true)
    expect(quoted).toMatchObject({ ok: true, kind: 'inline', markdown: 'item two' })
    expect(readSelection(editor)).toMatchObject({ ok: true, kind: 'inline', markdown: 'item two' })
  })
})
