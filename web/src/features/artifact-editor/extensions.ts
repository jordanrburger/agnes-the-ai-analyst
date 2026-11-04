import type { AnyExtension } from '@tiptap/core'
import { Table, TableCell, TableHeader, TableRow } from '@tiptap/extension-table'
import { TaskItem } from '@tiptap/extension-task-item'
import { TaskList } from '@tiptap/extension-task-list'
import { Paragraph } from '@tiptap/extension-paragraph'
import { Markdown } from '@tiptap/markdown'
import { StarterKit } from '@tiptap/starter-kit'
import { assistantExtensions } from './assistantSlot'
import { EditorStyle } from './editorStyle'
import { CommentMarks, QuoteHighlight } from './highlight'
import type { EditorMode } from './frontMatter'
import { OpaqueBlock } from './opaqueBlock'
import { pageExtensions } from './pageSlot'
import { IMAGE_DATA_URL, ResizableImage } from './resizableImage'

export { IMAGE_DATA_URL }

const BlockSafeParagraph = Paragraph.extend({
  parseMarkdown(token, helpers) {
    const tokens = token.tokens ?? []
    if (tokens.length === 1 && tokens[0]?.type === 'image') {
      return helpers.createNode('paragraph', undefined, helpers.parseInline(tokens))
    }
    return this.parent?.(token, helpers) ?? helpers.createNode('paragraph', undefined, [])
  },
})

export interface ExtensionOptions {
  getMode?: () => EditorMode
}

export function editorExtensions({ getMode }: ExtensionOptions = {}): AnyExtension[] {
  return [
    StarterKit.configure({
      underline: false,
      gapcursor: false,
      paragraph: false,
      heading: { levels: [1, 2, 3, 4, 5, 6] },
      link: { openOnClick: false, autolink: false, linkOnPaste: true },
    }),
    Markdown,
    BlockSafeParagraph,
    Table.configure({
      HTMLAttributes: { style: 'border-collapse:collapse' },
    }),
    TableRow,
    TableHeader.extend({ content: 'paragraph' }),
    TableCell.extend({ content: 'paragraph' }),
    TaskList,
    TaskItem.configure({ nested: true }),
    ResizableImage.configure({ allowBase64: true, inline: true }),
    OpaqueBlock,
    QuoteHighlight,
    CommentMarks,
    EditorStyle.configure({ getMode: getMode ?? (() => 'document') }),
    ...assistantExtensions(),
    ...pageExtensions(),
  ]
}
