import { Extension, type Editor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey, type Transaction } from '@tiptap/pm/state'
import { topLevelStarts } from '../transaction'

export const MAX_CONTEXT_CHARS = 2000
export const MAX_INSTRUCTION_CHARS = 500
export const DIAGRAM_LABEL = 'Diagram'
export const NEEDS_SUBJECT =
  'Describe the diagram in the box below, or select the text to turn into one.'

const SKIPPED: ReadonlySet<string> = new Set(['codeBlock', 'opaqueBlock', 'image'])

export const TOO_LONG_INSTRUCTION = `Keep the request under ${MAX_INSTRUCTION_CHARS} characters.`

const anchorKey = new PluginKey<boolean>('artifactDiagramAnchor')

export const DiagramAnchor = Extension.create({
  name: 'artifactDiagramAnchor',
  addProseMirrorPlugins() {
    return [
      new Plugin<boolean>({
        key: anchorKey,
        state: {
          init: () => false,
          apply: (transaction, placed) => placed || transaction.selectionSet,
        },
      }),
    ]
  },
})

export interface AnchorBlock {
  from: number
  to: number
  invalid: boolean
}

export function anchorBlock(doc: PmNode, position: number): AnchorBlock {
  const before = doc.resolve(position).nodeBefore
  return { from: before ? position - before.nodeSize : position, to: position, invalid: false }
}

export function followAnchor(anchor: AnchorBlock, transaction: Transaction): AnchorBlock {
  let { from, to, invalid } = anchor
  for (const map of transaction.mapping.maps) {
    let overlap = false
    map.forEach((oldStart: number, oldEnd: number) => {
      const insertion = oldStart === oldEnd
      if (insertion ? oldStart > from && oldStart < to : oldStart <= to && oldEnd >= from) {
        overlap = true
      }
    })
    if (overlap) invalid = true
    from = map.map(from, 1)
    to = map.map(to, -1)
  }
  if (from >= to) invalid = true
  return { from, to, invalid }
}

export function diagramAnchor(editor: Editor): number {
  const { selection, doc } = editor.state
  if (anchorKey.getState(editor.state) !== true) return doc.content.size
  const $to = doc.resolve(selection.to)
  return $to.depth === 0 ? $to.pos : $to.after(1)
}

export function isBoundary(doc: PmNode, position: number): boolean {
  return position === doc.content.size || topLevelStarts(doc).includes(position)
}

function proseLines(node: PmNode): string[] {
  if (SKIPPED.has(node.type.name)) return []
  if (node.isTextblock) return [node.textBetween(0, node.content.size, '\n', ' ')]
  const lines: string[] = []
  node.forEach((child) => lines.push(...proseLines(child)))
  return lines
}

export function nearbyText(doc: PmNode, position: number): string {
  const parts: string[] = []
  let total = 0
  const blocks: PmNode[] = []
  doc.forEach((node, offset) => {
    if (offset + node.nodeSize <= position) blocks.push(node)
  })
  for (let index = blocks.length - 1; index >= 0 && total < MAX_CONTEXT_CHARS; index -= 1) {
    const block = blocks[index] as PmNode
    const text = proseLines(block).join('\n').trim()
    if (!text) continue
    parts.unshift(text)
    total += text.length + 2
  }
  const joined = parts.join('\n\n')
  return joined.length > MAX_CONTEXT_CHARS
    ? joined.slice(joined.length - MAX_CONTEXT_CHARS)
    : joined
}
