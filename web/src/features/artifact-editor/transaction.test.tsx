import { Editor } from '@tiptap/core'
import { afterEach, describe, expect, it } from 'vitest'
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
