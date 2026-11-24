import type { AnyExtension } from '@tiptap/core'
import { Table, TableCell, TableHeader, TableRow } from '@tiptap/extension-table'
import { TaskItem } from '@tiptap/extension-task-item'
import { TaskList } from '@tiptap/extension-task-list'
import { Paragraph } from '@tiptap/extension-paragraph'
import { Markdown } from '@tiptap/markdown'
import { StarterKit } from '@tiptap/starter-kit'
import { assistantExtensions } from './assistantSlot'
import { EditorStyle } from './editorStyle'
import { AgnesChangeMarks } from './agnesMarks'
import { CommentMarks, QuoteHighlight } from './highlight'
import type { EditorMode } from './frontMatter'
import { MathBlock, MathInline, type FormulaTarget } from './mathNodes'
import { OpaqueBlock } from './opaqueBlock'
import { MarkdownOrderedList } from './orderedList'
import { EmbedLink } from './embedLink'
import { isPageHref, pageLinkId, pageLinkTitles, type LinkTarget } from './pageLinks'
import { pageExtensions } from './pageSlot'
import { PendingUpload } from './pendingUpload'
import { isAssetMarker } from './assets'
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
  onEditFormula?: (target: FormulaTarget) => void
  getLinkTargets?: () => readonly LinkTarget[]
  getArtifactId?: () => string | null
}

export function editorExtensions({
  getMode,
  onEditFormula,
  getLinkTargets,
  getArtifactId,
}: ExtensionOptions = {}): AnyExtension[] {
  return [
    StarterKit.configure({
      underline: false,
      gapcursor: false,
      paragraph: false,
      orderedList: false,
      heading: { levels: [1, 2, 3, 4, 5, 6] },
      link: false,
    }),
    EmbedLink.configure({
      openOnClick: false,
      autolink: false,
      linkOnPaste: true,
      isAllowedUri: (url, context) =>
        isPageHref(url)
          ? pageLinkId(url) !== null
          : isAssetMarker(url) || context.defaultValidate(url),
    }),
    Markdown,
    BlockSafeParagraph,
    MarkdownOrderedList,
    Table.configure({
      HTMLAttributes: { style: 'border-collapse:collapse' },
    }),
    TableRow,
    TableHeader.extend({ content: 'paragraph' }),
    TableCell.extend({ content: 'paragraph' }),
    TaskList,
    TaskItem.configure({ nested: true }),
    ResizableImage.configure({
      allowBase64: true,
      inline: true,
      artifactId: getArtifactId ?? (() => null),
    }),
    OpaqueBlock,
    PendingUpload,
    MathInline.configure({ onEdit: onEditFormula }),
    MathBlock.configure({ onEdit: onEditFormula }),
    QuoteHighlight,
    AgnesChangeMarks,
    CommentMarks,
    EditorStyle.configure({ getMode: getMode ?? (() => 'document') }),
    pageLinkTitles(getLinkTargets ?? (() => [])),
    ...assistantExtensions(),
    ...pageExtensions(),
  ]
}
