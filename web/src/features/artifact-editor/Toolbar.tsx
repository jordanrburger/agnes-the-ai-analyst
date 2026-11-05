import type { Editor } from '@tiptap/core'
import { useEditorState } from '@tiptap/react'
import { DropdownMenu, Separator } from '@keboola/design'
import {
  BoldIcon,
  Code2Icon,
  Columns3Icon,
  Heading1Icon,
  Heading2Icon,
  Heading3Icon,
  ImageIcon,
  ItalicIcon,
  LinkIcon,
  ListChecksIcon,
  ListIcon,
  ListOrderedIcon,
  MinusIcon,
  PlusIcon,
  QuoteIcon,
  Redo2Icon,
  Rows3Icon,
  SquareCodeIcon,
  StrikethroughIcon,
  TableIcon,
  Trash2Icon,
  Undo2Icon,
} from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { IconButton } from '../../patterns'
import { blocksNumbering } from './mathNodes'
import type { EditorMode } from './frontMatter'

interface ToolbarProps {
  editor: Editor
  mode: EditorMode
  lockedReason?: string
  onLink: () => void
  onImage: () => void
  mediaLabel?: boolean
  onFormula: (kind: 'inline' | 'block') => void
}

function useActive(editor: Editor) {
  return useEditorState({
    editor,
    selector: ({ editor: current }) => ({
      h1: current.isActive('heading', { level: 1 }),
      h2: current.isActive('heading', { level: 2 }),
      h3: current.isActive('heading', { level: 3 }),
      bold: current.isActive('bold'),
      italic: current.isActive('italic'),
      strike: current.isActive('strike'),
      code: current.isActive('code'),
      link: current.isActive('link'),
      bullet: current.isActive('bulletList'),
      ordered: current.isActive('orderedList'),
      task: current.isActive('taskList'),
      codeBlock: current.isActive('codeBlock'),
      quote: current.isActive('blockquote'),
      table: current.isActive('table'),
      nested:
        current.isActive('listItem') ||
        current.isActive('taskItem') ||
        current.isActive('blockquote') ||
        current.isActive('table'),
      numberingBlocked: blocksNumbering(
        current.state.doc,
        current.state.selection.from,
        current.state.selection.to,
      ),
      canUndo: current.can().undo(),
      canRedo: current.can().redo(),
    }),
  })
}

const NUMBERING_BLOCKED =
  'Not available here: a formula with a % comment over several lines cannot go in a numbered list.'

const NESTED = 'Not available inside a list, quote or table.'

function Tool({
  label,
  active = false,
  disabledReason,
  onClick,
  children,
}: {
  label: string
  active?: boolean
  disabledReason?: string
  onClick: () => void
  children: ReactNode
}) {
  return (
    <IconButton
      label={label}
      variant={active ? 'secondary' : 'invisible'}
      size="icon-sm"
      aria-pressed={active}
      disabledReason={disabledReason}
      onMouseDown={(event) => event.preventDefault()}
      onClick={onClick}
    >
      {children}
    </IconButton>
  )
}

export function Toolbar({
  editor,
  mode,
  lockedReason,
  onLink,
  onImage,
  onFormula,
  mediaLabel,
}: ToolbarProps) {
  const on = useActive(editor)
  const run = () => editor.chain().focus()
  const breakLabel = mode === 'slides' ? 'Page break' : 'Divider'
  return (
    <div
      role="toolbar"
      aria-label="Formatting"
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 2,
        overflowX: 'auto',
        flexWrap: 'nowrap',
      }}
    >
      <Tool
        label="Undo"
        disabledReason={lockedReason ?? (on.canUndo ? undefined : 'Nothing to undo.')}
        onClick={() => run().undo().run()}
      >
        <Undo2Icon aria-hidden size={16} />
      </Tool>
      <Tool
        label="Redo"
        disabledReason={lockedReason ?? (on.canRedo ? undefined : 'Nothing to redo.')}
        onClick={() => run().redo().run()}
      >
        <Redo2Icon aria-hidden size={16} />
      </Tool>
      <Separator orientation="vertical" />
      <Tool
        label="Heading 1"
        active={on.h1}
        disabledReason={lockedReason}
        onClick={() => run().toggleHeading({ level: 1 }).run()}
      >
        <Heading1Icon aria-hidden size={16} />
      </Tool>
      <Tool
        label="Heading 2"
        active={on.h2}
        disabledReason={lockedReason}
        onClick={() => run().toggleHeading({ level: 2 }).run()}
      >
        <Heading2Icon aria-hidden size={16} />
      </Tool>
      <Tool
        label="Heading 3"
        active={on.h3}
        disabledReason={lockedReason}
        onClick={() => run().toggleHeading({ level: 3 }).run()}
      >
        <Heading3Icon aria-hidden size={16} />
      </Tool>
      <Separator orientation="vertical" />
      <Tool
        label="Bold"
        active={on.bold}
        disabledReason={lockedReason}
        onClick={() => run().toggleBold().run()}
      >
        <BoldIcon aria-hidden size={16} />
      </Tool>
      <Tool
        label="Italic"
        active={on.italic}
        disabledReason={lockedReason}
        onClick={() => run().toggleItalic().run()}
      >
        <ItalicIcon aria-hidden size={16} />
      </Tool>
      <Tool
        label="Strikethrough"
        active={on.strike}
        disabledReason={lockedReason}
        onClick={() => run().toggleStrike().run()}
      >
        <StrikethroughIcon aria-hidden size={16} />
      </Tool>
      <Tool
        label="Inline code"
        active={on.code}
        disabledReason={lockedReason}
        onClick={() => run().toggleCode().run()}
      >
        <Code2Icon aria-hidden size={16} />
      </Tool>
      <Tool label="Link" active={on.link} disabledReason={lockedReason} onClick={onLink}>
        <LinkIcon aria-hidden size={16} />
      </Tool>
      <Separator orientation="vertical" />
      <Tool
        label="Bulleted list"
        active={on.bullet}
        disabledReason={lockedReason}
        onClick={() => run().toggleBulletList().run()}
      >
        <ListIcon aria-hidden size={16} />
      </Tool>
      <Tool
        label="Numbered list"
        active={on.ordered}
        disabledReason={lockedReason ?? (on.numberingBlocked ? NUMBERING_BLOCKED : undefined)}
        onClick={() => run().toggleOrderedList().run()}
      >
        <ListOrderedIcon aria-hidden size={16} />
      </Tool>
      <Tool
        label="Checklist"
        active={on.task}
        disabledReason={lockedReason}
        onClick={() => run().toggleTaskList().run()}
      >
        <ListChecksIcon aria-hidden size={16} />
      </Tool>
      <Separator orientation="vertical" />
      <Tool
        label="Quote"
        active={on.quote}
        disabledReason={lockedReason}
        onClick={() => run().toggleBlockquote().run()}
      >
        <QuoteIcon aria-hidden size={16} />
      </Tool>
      <Tool
        label="Code block"
        active={on.codeBlock}
        disabledReason={lockedReason}
        onClick={() => run().toggleCodeBlock().run()}
      >
        <SquareCodeIcon aria-hidden size={16} />
      </Tool>
      <Tool
        label={breakLabel}
        disabledReason={lockedReason ?? (on.nested ? NESTED : undefined)}
        onClick={() => run().setHorizontalRule().run()}
      >
        <MinusIcon aria-hidden size={16} />
      </Tool>
      {on.table && (
        <>
          <Separator orientation="vertical" />
          <Tool
            label="Add row below"
            disabledReason={lockedReason}
            onClick={() => run().addRowAfter().run()}
          >
            <Rows3Icon aria-hidden size={16} />
          </Tool>
          <Tool
            label="Add column after"
            disabledReason={lockedReason}
            onClick={() => run().addColumnAfter().run()}
          >
            <Columns3Icon aria-hidden size={16} />
          </Tool>
          <Tool
            label="Delete row"
            disabledReason={lockedReason}
            onClick={() => run().deleteRow().run()}
          >
            <Trash2Icon aria-hidden size={16} />
          </Tool>
          <Tool
            label="Delete column"
            disabledReason={lockedReason}
            onClick={() => run().deleteColumn().run()}
          >
            <Trash2Icon aria-hidden size={16} />
          </Tool>
          <Tool
            label="Delete table"
            disabledReason={lockedReason}
            onClick={() => run().deleteTable().run()}
          >
            <TableIcon aria-hidden size={16} />
          </Tool>
        </>
      )}
      <Separator orientation="vertical" />
      <DropdownMenu>
        <DropdownMenu.Trigger asChild>
          <IconButton
            label="Insert"
            variant="secondary"
            size="icon-sm"
            disabledReason={lockedReason}
          >
            <PlusIcon aria-hidden size={16} />
          </IconButton>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="start">
          <DropdownMenu.Item
            disabled={on.nested}
            title={on.nested ? NESTED : undefined}
            onSelect={() => run().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()}
          >
            Table
          </DropdownMenu.Item>
          <DropdownMenu.Item onSelect={onImage}>
            <ImageIcon aria-hidden size={14} /> {mediaLabel ? 'Image, video or audio' : 'Image'}
          </DropdownMenu.Item>
          <DropdownMenu.Item onSelect={() => onFormula('inline')}>
            Formula (in text)
          </DropdownMenu.Item>
          <DropdownMenu.Item
            disabled={on.table}
            title={on.table ? 'Not available inside a table.' : undefined}
            onSelect={() => onFormula('block')}
          >
            Formula (own line)
          </DropdownMenu.Item>
          <DropdownMenu.Item
            disabled={on.nested}
            title={on.nested ? NESTED : undefined}
            onSelect={() => run().setHorizontalRule().run()}
          >
            {breakLabel}
          </DropdownMenu.Item>
          <DropdownMenu.Item onSelect={() => run().toggleCodeBlock().run()}>
            Code block
          </DropdownMenu.Item>
          <DropdownMenu.Item onSelect={() => run().toggleTaskList().run()}>
            Checklist
          </DropdownMenu.Item>
          <DropdownMenu.Item onSelect={() => run().toggleBlockquote().run()}>
            Quote
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu>
    </div>
  )
}
