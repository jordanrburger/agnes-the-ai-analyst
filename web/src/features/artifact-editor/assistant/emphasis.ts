import type { Editor, JSONContent } from '@tiptap/core'

export interface EmphasisSegment {
  text: string
  strong: boolean
  em: boolean
}

const STRONG: ReadonlySet<string> = new Set(['bold', 'strong'])
const EM: ReadonlySet<string> = new Set(['italic', 'em'])

const MARKUP = /<\/?[a-z!][^>]*>/i

function plain(text: string): EmphasisSegment[] {
  return text ? [{ text, strong: false, em: false }] : []
}

export function parseEmphasis(editor: Editor, text: string): EmphasisSegment[] {
  const manager = editor.isDestroyed ? null : editor.markdown
  if (!manager || MARKUP.test(text)) return plain(text)
  let doc: JSONContent
  try {
    doc = manager.parse(text)
  } catch {
    return plain(text)
  }
  const blocks = doc.content ?? []
  const only = blocks.length === 1 ? blocks[0] : undefined
  if (!only || only.type !== 'paragraph') return plain(text)
  const out: EmphasisSegment[] = []
  for (const child of only.content ?? []) {
    if (child.type !== 'text' || typeof child.text !== 'string') return plain(text)
    const names = (child.marks ?? []).map((mark) => String(mark.type))
    if (names.some((name) => !STRONG.has(name) && !EM.has(name))) return plain(text)
    out.push({
      text: child.text,
      strong: names.some((name) => STRONG.has(name)),
      em: names.some((name) => EM.has(name)),
    })
  }
  return out
}

export function emphasisNodes(editor: Editor, text: string): Node[] {
  return parseEmphasis(editor, text).map((segment) => {
    let node: Node = document.createTextNode(segment.text)
    if (segment.em) {
      const wrapper = document.createElement('em')
      wrapper.append(node)
      node = wrapper
    }
    if (segment.strong) {
      const wrapper = document.createElement('strong')
      wrapper.append(node)
      node = wrapper
    }
    return node
  })
}
