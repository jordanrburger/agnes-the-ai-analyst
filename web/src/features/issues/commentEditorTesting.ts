import { act, fireEvent } from '@testing-library/react'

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

export function selectAllText(box: HTMLElement) {
  const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT)
  const texts: Text[] = []
  while (walker.nextNode()) texts.push(walker.currentNode as Text)
  const first = texts[0]
  const last = texts.at(-1)
  if (!first || !last) throw new Error('no text to select')
  const range = document.createRange()
  range.setStart(first, 0)
  range.setEnd(last, last.length)
  act(() => {
    const selection = document.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
    document.dispatchEvent(new Event('selectionchange'))
  })
}

export interface Transfer {
  files?: File[]
  folders?: string[]
  text?: string
  html?: string
}

function item(name: string, file: File, isDirectory: boolean) {
  return {
    kind: 'file',
    type: file.type,
    getAsFile: () => file,
    webkitGetAsEntry: () => ({ isFile: !isDirectory, isDirectory, name }),
  }
}

function fakeDataTransfer({ files = [], folders = [], text, html }: Transfer) {
  const data = new Map<string, string>()
  if (html !== undefined) data.set('text/html', html)
  if (text !== undefined) data.set('text/plain', text)
  const folderFiles = folders.map((name) => new File([], name))
  return {
    types: [...data.keys(), ...(files.length + folders.length > 0 ? ['Files'] : [])],
    files: [...files, ...folderFiles],
    items: [
      ...files.map((file) => item(file.name, file, false)),
      ...folderFiles.map((file) => item(file.name, file, true)),
    ],
    dropEffect: 'none',
    effectAllowed: 'all',
    getData: (type: string) => data.get(type) ?? '',
  }
}

class DragEvent extends Event {}
class ClipboardEvent extends Event {}

const EVENT_CLASSES = { DragEvent, ClipboardEvent }

function prevented(dispatch: () => boolean): boolean {
  const installed = Object.entries(EVENT_CLASSES).filter(([name]) => !(name in globalThis))
  for (const [name, value] of installed) {
    Object.defineProperty(globalThis, name, { configurable: true, writable: true, value })
  }
  try {
    return !dispatch()
  } finally {
    for (const [name] of installed) Reflect.deleteProperty(globalThis, name)
  }
}

const DRAG = {
  dragenter: fireEvent.dragEnter,
  dragover: fireEvent.dragOver,
  dragleave: fireEvent.dragLeave,
  drop: fireEvent.drop,
}

export function dragOn(target: Element, type: keyof typeof DRAG, transfer: Transfer): boolean {
  return prevented(() => DRAG[type](target, { dataTransfer: fakeDataTransfer(transfer) }))
}

export function dropOn(target: Element, transfer: Transfer): boolean {
  return dragOn(target, 'drop', transfer)
}

export function pasteInto(target: Element, transfer: Transfer): boolean {
  return prevented(() => fireEvent.paste(target, { clipboardData: fakeDataTransfer(transfer) }))
}
