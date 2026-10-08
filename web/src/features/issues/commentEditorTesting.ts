import { act } from '@testing-library/react'

interface LexicalLike {
  parseEditorState: (json: string) => unknown
  setEditorState: (state: unknown) => void
  focus: (callback?: () => void, options?: { defaultSelection?: 'rootStart' | 'rootEnd' }) => void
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

export function placeCaretAtEnd(box: HTMLElement) {
  const editor = lexicalEditor(box)
  act(() => {
    editor.focus(undefined, { defaultSelection: 'rootEnd' })
  })
}

export interface Transfer {
  files?: File[]
  text?: string
  html?: string
}

function fakeDataTransfer({ files = [], text, html }: Transfer) {
  const data = new Map<string, string>()
  if (html !== undefined) data.set('text/html', html)
  if (text !== undefined) data.set('text/plain', text)
  return {
    types: [...data.keys(), ...(files.length > 0 ? ['Files'] : [])],
    files,
    dropEffect: 'none',
    effectAllowed: 'all',
    getData: (type: string) => data.get(type) ?? '',
  }
}

class DragEvent extends Event {
  readonly dataTransfer: ReturnType<typeof fakeDataTransfer>
  readonly clientX = 0
  readonly clientY = 0
  constructor(type: string, transfer: Transfer) {
    super(type, { bubbles: true, cancelable: true })
    this.dataTransfer = fakeDataTransfer(transfer)
  }
}

class ClipboardEvent extends Event {
  readonly clipboardData: ReturnType<typeof fakeDataTransfer>
  constructor(type: string, transfer: Transfer) {
    super(type, { bubbles: true, cancelable: true })
    this.clipboardData = fakeDataTransfer(transfer)
  }
}

function installEventClass(name: string, klass: unknown) {
  if (name in globalThis) return
  Object.defineProperty(globalThis, name, { configurable: true, writable: true, value: klass })
}

function fire(target: Element, event: Event): Event {
  installEventClass('DragEvent', DragEvent)
  installEventClass('ClipboardEvent', ClipboardEvent)
  act(() => {
    target.dispatchEvent(event)
  })
  return event
}

export function dragOn(
  target: Element,
  type: 'dragenter' | 'dragover' | 'dragleave',
  transfer: Transfer,
) {
  return fire(target, new DragEvent(type, transfer))
}

export function dropOn(target: Element, transfer: Transfer) {
  return fire(target, new DragEvent('drop', transfer))
}

export function pasteInto(target: Element, transfer: Transfer) {
  return fire(target, new ClipboardEvent('paste', transfer))
}
