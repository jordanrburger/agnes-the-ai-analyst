import { Node, type Editor, type JSONContent } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'

export const PENDING_NODE = 'assetPending'

export type Settled =
  | { image: { src: string; alt: string } }
  | { link: { href: string; text: string } }
  | null

const PENDING_STYLE =
  'display:inline-block;padding:.25rem .5rem;border-radius:var(--ds-radius-sm);background:var(--ds-surface-sunken);color:var(--ds-text-muted);font-size:.8125rem'

export const PendingUpload = Node.create({
  name: PENDING_NODE,
  group: 'inline',
  inline: true,
  atom: true,
  selectable: false,

  addAttributes() {
    return { id: { default: '' }, label: { default: '' } }
  },

  parseHTML() {
    return []
  },

  renderHTML({ node }) {
    return ['span', { style: PENDING_STYLE }, `Uploading ${String(node.attrs.label ?? '')}`]
  },

  renderMarkdown: () => '',
})

export function withoutPending(node: JSONContent): JSONContent {
  if (!node.content) return node
  return {
    ...node,
    content: node.content.filter((child) => child.type !== PENDING_NODE).map(withoutPending),
  }
}

function find(editor: Editor, id: string): { pos: number; node: PmNode } | null {
  let found: { pos: number; node: PmNode } | null = null
  editor.state.doc.descendants((node, pos) => {
    if (found) return false
    if (node.type.name === PENDING_NODE && node.attrs.id === id) found = { pos, node }
    return true
  })
  return found
}

export function beginPending(editor: Editor, id: string, label: string): void {
  if (editor.isDestroyed) return
  editor
    .chain()
    .focus()
    .insertContent({ type: PENDING_NODE, attrs: { id, label } })
    .run()
}

export function settlePending(editor: Editor, id: string, settled: Settled): void {
  if (editor.isDestroyed) return
  const at = find(editor, id)
  if (!at) return
  const range = { from: at.pos, to: at.pos + at.node.nodeSize }
  if (settled === null) {
    const tr = editor.state.tr.delete(range.from, range.to).setMeta('addToHistory', false)
    editor.view.dispatch(tr)
    return
  }
  const content =
    'image' in settled
      ? { type: 'image', attrs: settled.image }
      : {
          type: 'text',
          text: settled.link.text,
          marks: [{ type: 'link', attrs: { href: settled.link.href } }],
        }
  editor.chain().insertContentAt(range, content).run()
}
