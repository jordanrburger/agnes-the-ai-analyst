import { mergeAttributes, type AnyExtension } from '@tiptap/core'
import { Image } from '@tiptap/extension-image'
import { Table, TableCell, TableHeader, TableRow, TableView } from '@tiptap/extension-table'
import { TaskItem } from '@tiptap/extension-task-item'
import { TaskList } from '@tiptap/extension-task-list'
import { Markdown } from '@tiptap/markdown'
import { StarterKit } from '@tiptap/starter-kit'
import { EditorStyle } from './editorStyle'
import { QuoteHighlight } from './highlight'
import type { EditorMode } from './frontMatter'
import { OpaqueBlock } from './opaqueBlock'

export const IMAGE_DATA_URL = /^data:image\/(?:png|jpeg|gif|webp);base64,/i

const IMAGE_STYLE = 'max-width:100%;height:auto;border-radius:var(--ds-radius-sm)'
const INERT_IMAGE_STYLE =
  'display:inline-block;padding:.25rem .5rem;border-radius:var(--ds-radius-sm);background:var(--ds-surface-sunken);color:var(--ds-text-muted);font-size:.8125rem'

const SafeImage = Image.extend({
  renderHTML({ node, HTMLAttributes }) {
    const src = String(node.attrs.src ?? '')
    if (IMAGE_DATA_URL.test(src)) {
      return ['img', mergeAttributes(HTMLAttributes, { style: IMAGE_STYLE })]
    }
    const alt = String(node.attrs.alt ?? '').trim()
    return [
      'span',
      { style: INERT_IMAGE_STYLE },
      `Image from another site, not shown${alt ? `: ${alt}` : ''}`,
    ]
  },
})

class FullWidthTableView extends TableView {
  constructor(...args: ConstructorParameters<typeof TableView>) {
    super(...args)
    this.fill()
  }

  update(node: Parameters<TableView['update']>[0]): boolean {
    const same = super.update(node)
    if (same) this.fill()
    return same
  }

  private fill() {
    this.table.style.width = '100%'
    this.table.style.minWidth = ''
  }
}

export interface ExtensionOptions {
  getMode?: () => EditorMode
}

export function editorExtensions({ getMode }: ExtensionOptions = {}): AnyExtension[] {
  return [
    StarterKit.configure({
      underline: false,
      gapcursor: false,
      heading: { levels: [1, 2, 3, 4, 5, 6] },
      link: { openOnClick: false, autolink: false, linkOnPaste: true },
    }),
    Markdown,
    Table.configure({
      View: FullWidthTableView,
      HTMLAttributes: { style: 'table-layout:fixed;border-collapse:collapse' },
    }),
    TableRow,
    TableHeader.extend({ content: 'paragraph' }),
    TableCell.extend({ content: 'paragraph' }),
    TaskList,
    TaskItem.configure({ nested: true }),
    SafeImage.configure({ allowBase64: true, inline: true }),
    OpaqueBlock,
    QuoteHighlight,
    EditorStyle.configure({ getMode: getMode ?? (() => 'document') }),
  ]
}
