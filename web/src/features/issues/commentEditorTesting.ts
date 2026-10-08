import { act } from '@testing-library/react'

interface LexicalLike {
  parseEditorState: (json: string) => unknown
  setEditorState: (state: unknown) => void
}

function lexicalEditor(box: HTMLElement): LexicalLike {
  const editor = (box as HTMLElement & { __lexicalEditor?: LexicalLike }).__lexicalEditor
  if (!editor) throw new Error('not a Lexical editor root')
  return editor
}

function paragraphState(text: string): string {
  const children = text
    ? [{ detail: 0, format: 0, mode: 'normal', style: '', text, type: 'text', version: 1 }]
    : []
  return JSON.stringify({
    root: {
      children: [
        {
          children,
          direction: null,
          format: '',
          indent: 0,
          type: 'paragraph',
          version: 1,
          textFormat: 0,
          textStyle: '',
        },
      ],
      direction: null,
      format: '',
      indent: 0,
      type: 'root',
      version: 1,
    },
  })
}

export function typeComment(box: HTMLElement, text: string) {
  const editor = lexicalEditor(box)
  const next = `${box.textContent ?? ''}${text}`
  act(() => {
    editor.setEditorState(editor.parseEditorState(paragraphState(next)))
  })
}
