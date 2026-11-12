import { leafTextOf } from './mathNodes'
import type { Editor, JSONContent } from '@tiptap/core'
import { serializeContent } from './document'

export const IMAGE_PLACEHOLDER = 'agnes-image-placeholder'

export interface EditorSelection {
  from: number
  to: number
  text: string
  markdown: string
}

export interface EditorSnapshot {
  markdown: string
  title: string
  revision: number
  selection: EditorSelection | null
}

function withImagePlaceholders(node: JSONContent): JSONContent {
  if (node.type === 'image') {
    return { ...node, attrs: { ...node.attrs, src: IMAGE_PLACEHOLDER } }
  }
  if (!node.content) return node
  return { ...node, content: node.content.map(withImagePlaceholders) }
}

export function captureSnapshot(
  editor: Editor,
  { frontMatter, title, revision }: { frontMatter: string; title: string; revision: number },
): EditorSnapshot {
  const markdown = frontMatter + serializeContent(editor, withImagePlaceholders(editor.getJSON()))
  const { from, to, empty } = editor.state.selection
  if (empty) return { markdown, title, revision, selection: null }
  const content = editor.state.doc.slice(from, to, true).content.toJSON() as JSONContent[]
  return {
    markdown,
    title,
    revision,
    selection: {
      from,
      to,
      text: editor.state.doc.textBetween(from, to, '\n\n', leafTextOf),
      markdown: serializeContent(editor, withImagePlaceholders({ type: 'doc', content })),
    },
  }
}
