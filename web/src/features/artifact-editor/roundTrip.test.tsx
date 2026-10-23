import { Editor } from '@tiptap/core'
import { describe, expect, it } from 'vitest'
import {
  composeMarkdown,
  contentKey,
  prepare,
  serializeBody,
  verifyRoundTrip,
  writesBackSame,
} from './document'
import { editorExtensions } from './extensions'
import { detectMode, withMode } from './frontMatter'
import { locateQuote } from './highlight'
import { KEPT, MODES, REFUSED } from './roundTrip.corpus'

type Opened = { refusal: string } | { editor: Editor; frontMatter: string }

function open(markdown: string): Opened {
  const prepared = prepare(markdown)
  if (prepared.refusal) return { refusal: prepared.refusal }
  const editor = new Editor({
    extensions: editorExtensions(),
    content: prepared.body,
    contentType: 'markdown',
  })
  const bad = verifyRoundTrip(editor, prepared.body, () => editorExtensions())
  if (bad) {
    editor.destroy()
    return { refusal: bad }
  }
  return { editor, frontMatter: prepared.frontMatter }
}

function save(markdown: string, edit?: (editor: Editor) => void): string {
  const opened = open(markdown)
  if ('refusal' in opened) throw new Error(`refused: ${opened.refusal}`)
  try {
    edit?.(opened.editor)
    return composeMarkdown(opened.frontMatter, opened.editor)
  } finally {
    opened.editor.destroy()
  }
}

describe('what the editor writes back', () => {
  it.each(KEPT)('$name', ({ input, output, verbatim }) => {
    const written = save(input)
    expect(written).toBe(output)
    for (const part of verbatim ?? []) expect(written).toContain(part)
    expect(save(written)).toBe(written)
  })

  it.each(REFUSED)('refuses a document with $name before anything is saved', ({ input }) => {
    expect(open(input)).toHaveProperty('refusal')
  })

  it('does not mistake a space typed at the end of a line for a change in meaning', () => {
    const opened = open('First line\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    opened.editor.commands.insertContentAt(
      opened.editor.state.doc.content.size - 1,
      'and a trailing space ',
    )
    const written = serializeBody(opened.editor)
    expect(writesBackSame(opened.editor, written, () => editorExtensions())).toBe(true)
    opened.editor.destroy()
  })

  it('counts an indentation-only edit in a code block as a change', () => {
    const opened = open('```\na\n```\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    const before = contentKey(opened.editor)
    opened.editor.commands.insertContentAt(1, '  ')
    expect(contentKey(opened.editor)).not.toBe(before)
    expect(serializeBody(opened.editor)).toContain('  a')
    opened.editor.destroy()
  })

  it('finds a quote that spans two paragraphs', () => {
    const opened = open('First paragraph ends here.\n\nSecond paragraph starts here.\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    expect(
      locateQuote(opened.editor.state.doc, { exact: 'ends here. Second paragraph starts' }),
    ).not.toBeNull()
    opened.editor.destroy()
  })

  it('keeps the header and the parts it cannot edit when text changes around them', () => {
    const input =
      '---\ntitle: T\nagnes:\n  mode: slides\n---\n\n# Title\n\n| a | b |\n| - | - |\n| 1 | 2 |\n\n```mermaid\ngraph TD\n  A-->B\n```\n\n<!-- keep -->\n\n---\n\nSecond page\n'
    const written = save(input, (editor) => {
      editor.commands.setTextSelection(1)
      editor.commands.insertContent('New ')
    })
    expect(written.startsWith('---\ntitle: T\nagnes:\n  mode: slides\n---\n\n# New Title\n')).toBe(
      true,
    )
    expect(written).toContain('```mermaid\ngraph TD\n  A-->B\n```\n')
    expect(written).toContain('<!-- keep -->\n')
    expect(written).toContain('\n---\n\nSecond page\n')
    expect(save(written)).toBe(written)
  })
})

describe('the document mode in the header', () => {
  it.each(MODES)('$name', ({ input, to, output }) => {
    expect(withMode(input, to)).toBe(output)
    if (output !== null) expect(detectMode(output)).toBe(to)
  })
})
