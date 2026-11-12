import { Editor } from '@tiptap/core'
import { afterEach, describe, expect, it } from 'vitest'
import { editorExtensions } from '../extensions'
import { parseEmphasis } from './emphasis'

const made: Editor[] = []

function open(): Editor {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: '',
    contentType: 'markdown',
  })
  made.push(editor)
  return editor
}

afterEach(() => {
  while (made.length) made.pop()?.destroy()
})

function show(text: string): string {
  return parseEmphasis(open(), text)
    .map((s) => `${s.strong ? '<s>' : ''}${s.em ? '<e>' : ''}${s.text}`)
    .join('|')
}

describe('the summary emphasis follows the editor Markdown parser', () => {
  it('renders nested emphasis without literal stars', () => {
    const out = parseEmphasis(open(), '**bold *italic***')
    expect(out.map((s) => s.text).join('')).toBe('bold italic')
    expect(out.find((s) => s.text === 'italic')).toMatchObject({ strong: true, em: true })
  })

  it('drops the backslash of an escaped asterisk', () => {
    expect(
      parseEmphasis(open(), '2\\*3\\*4')
        .map((s) => s.text)
        .join(''),
    ).toBe('2*3*4')
  })

  it('leaves snake_case_words alone', () => {
    expect(show('use snake_case_words here')).toBe('use snake_case_words here')
  })

  it('keeps literal markup as text', () => {
    expect(
      parseEmphasis(open(), 'a <b>x</b> b')
        .map((s) => s.text)
        .join(''),
    ).toBe('a <b>x</b> b')
  })
})
