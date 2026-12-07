import type { ChainedCommands, Editor } from '@tiptap/core'
import type { EditorMode } from './frontMatter'
import { foldText, matchesAllTerms } from '../../patterns/quickFilter'

export type BlockId =
  | 'text'
  | 'h1'
  | 'h2'
  | 'h3'
  | 'bullet'
  | 'ordered'
  | 'task'
  | 'quote'
  | 'codeBlock'
  | 'table'
  | 'image'
  | 'formulaInline'
  | 'formulaBlock'
  | 'divider'

export interface Block {
  id: BlockId
  label: string
  group: 'Text' | 'Insert'
  words: string
  shortcut?: string
  turnInto: boolean
  nestedReason?: boolean
  tableReason?: boolean
  headingReason?: boolean
  apply?: (chain: ChainedCommands) => ChainedCommands
}

export const NESTED = 'Not available inside a list, quote or table.'

export const IN_TABLE = 'Not available inside a table.'

export const IN_HEADING = 'Formulas can’t go in a heading.'

export const NUMBERING_BLOCKED =
  'Not available here: a formula with a % comment over several lines cannot go in a numbered list.'

export function blocks(mode: EditorMode, { media = false }: { media?: boolean } = {}): Block[] {
  return [
    {
      id: 'text',
      label: 'Text',
      group: 'Text',
      words: 'paragraph plain body',
      turnInto: true,
      apply: (c) => c.setParagraph(),
    },
    {
      id: 'h1',
      label: 'Heading 1',
      group: 'Text',
      words: 'h1 title heading',
      shortcut: '#',
      turnInto: true,
      apply: (c) => c.setHeading({ level: 1 }),
    },
    {
      id: 'h2',
      label: 'Heading 2',
      group: 'Text',
      words: 'h2 subtitle heading section',
      shortcut: '##',
      turnInto: true,
      apply: (c) => c.setHeading({ level: 2 }),
    },
    {
      id: 'h3',
      label: 'Heading 3',
      group: 'Text',
      words: 'h3 heading',
      shortcut: '###',
      turnInto: true,
      apply: (c) => c.setHeading({ level: 3 }),
    },
    {
      id: 'bullet',
      label: 'Bulleted list',
      group: 'Text',
      words: 'ul unordered list bullets',
      shortcut: '-',
      turnInto: true,
      apply: (c) => c.toggleBulletList(),
    },
    {
      id: 'ordered',
      label: 'Numbered list',
      group: 'Text',
      words: 'ol ordered list numbers',
      shortcut: '1.',
      turnInto: true,
      apply: (c) => c.toggleOrderedList(),
    },
    {
      id: 'task',
      label: 'Checklist',
      group: 'Text',
      words: 'todo task checkbox list',
      shortcut: '[ ]',
      turnInto: true,
      apply: (c) => c.toggleTaskList(),
    },
    {
      id: 'quote',
      label: 'Quote',
      group: 'Text',
      words: 'blockquote citation',
      shortcut: '>',
      turnInto: true,
      apply: (c) => c.toggleBlockquote(),
    },
    {
      id: 'codeBlock',
      label: 'Code block',
      group: 'Text',
      words: 'pre code snippet sql',
      shortcut: '```',
      turnInto: true,
      apply: (c) => c.toggleCodeBlock(),
    },
    {
      id: 'table',
      label: 'Table',
      group: 'Insert',
      words: 'grid rows columns',
      turnInto: false,
      nestedReason: true,
      apply: (c) => c.insertTable({ rows: 3, cols: 3, withHeaderRow: true }),
    },
    {
      id: 'image',
      label: media ? 'Image, video or audio' : 'Image',
      group: 'Insert',
      words: media ? 'picture photo upload media video audio sound movie' : 'picture photo upload',
      turnInto: false,
    },
    {
      id: 'formulaInline',
      label: 'Formula in text',
      group: 'Insert',
      words: 'math equation latex tex katex inline',
      turnInto: false,
      headingReason: true,
    },
    {
      id: 'formulaBlock',
      label: 'Formula on its own line',
      group: 'Insert',
      words: 'math equation latex tex katex block display',
      turnInto: false,
      tableReason: true,
    },
    {
      id: 'divider',
      label: mode === 'slides' ? 'Page break' : 'Divider',
      group: 'Insert',
      words: 'hr rule line separator break slide',
      shortcut: '---',
      turnInto: false,
      nestedReason: true,
      apply: (c) => c.setHorizontalRule(),
    },
  ]
}

export type TableActionId = 'addRow' | 'addColumn' | 'deleteRow' | 'deleteColumn' | 'deleteTable'

export interface TableAction {
  id: TableActionId
  label: string
  words: string
  apply: (chain: ChainedCommands) => ChainedCommands
}

export const TABLE_ACTIONS: TableAction[] = [
  { id: 'addRow', label: 'Add row below', words: 'row insert', apply: (c) => c.addRowAfter() },
  {
    id: 'addColumn',
    label: 'Add column after',
    words: 'column insert',
    apply: (c) => c.addColumnAfter(),
  },
  { id: 'deleteRow', label: 'Delete row', words: 'row remove', apply: (c) => c.deleteRow() },
  {
    id: 'deleteColumn',
    label: 'Delete column',
    words: 'column remove',
    apply: (c) => c.deleteColumn(),
  },
  {
    id: 'deleteTable',
    label: 'Delete table',
    words: 'table remove',
    apply: (c) => c.deleteTable(),
  },
]

export function matchTableActions(query: string): TableAction[] {
  const q = foldText(query.trim())
  if (!q) return TABLE_ACTIONS
  return TABLE_ACTIONS.filter(
    (action) =>
      matchesAllTerms(action.label, q) ||
      action.words.split(' ').some((word) => word.startsWith(q)),
  )
}

export function matchBlocks(all: Block[], query: string): Block[] {
  const q = query.trim().toLowerCase()
  if (!q) return all
  return all
    .map((block) => {
      const label = block.label.toLowerCase()
      const rank = label.startsWith(q)
        ? 0
        : q.length >= 3 && label.includes(q)
          ? 1
          : block.words.split(' ').some((word) => word.startsWith(q))
            ? 2
            : -1
      return { block, rank }
    })
    .filter((entry) => entry.rank >= 0)
    .sort((a, b) => a.rank - b.rank)
    .map((entry) => entry.block)
}

export function isNested(editor: Editor): boolean {
  return (
    editor.isActive('listItem') ||
    editor.isActive('taskItem') ||
    editor.isActive('blockquote') ||
    editor.isActive('table')
  )
}

export function currentBlock(editor: Editor): BlockId {
  if (editor.isActive('heading', { level: 1 })) return 'h1'
  if (editor.isActive('heading', { level: 2 })) return 'h2'
  if (editor.isActive('heading', { level: 3 })) return 'h3'
  if (editor.isActive('codeBlock')) return 'codeBlock'
  if (editor.isActive('taskList')) return 'task'
  if (editor.isActive('orderedList')) return 'ordered'
  if (editor.isActive('bulletList')) return 'bullet'
  if (editor.isActive('blockquote')) return 'quote'
  return 'text'
}
