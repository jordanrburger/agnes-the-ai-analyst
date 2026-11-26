import type { Editor } from '@tiptap/core'
import { useEditorState } from '@tiptap/react'
import { BubbleMenu } from '@tiptap/react/menus'
import { Button, Separator } from '@keboola/design'
import {
  BoldIcon,
  CheckIcon,
  ChevronDownIcon,
  ChevronLeftIcon,
  Code2Icon,
  ItalicIcon,
  LinkIcon,
  PiIcon,
  StrikethroughIcon,
} from '@keboola/design/icons'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { IconButton } from '../../patterns'
import { BLOCK_ICON } from './blockIcons'
import { NUMBERING_BLOCKED, blocks, currentBlock, type BlockId } from './blocks'
import type { EditorMode } from './frontMatter'
import { blocksNumbering } from './mathNodes'

type Row = 'marks' | 'blocks' | 'agnes'

const WRAPPERS: BlockId[] = ['bullet', 'ordered', 'task', 'quote']

function Mark({
  label,
  active,
  onClick,
  children,
}: {
  label: string
  active: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <IconButton
      label={label}
      variant={active ? 'secondary' : 'invisible'}
      size="icon-sm"
      aria-pressed={active}
      onMouseDown={(event) => event.preventDefault()}
      onClick={onClick}
    >
      {children}
    </IconButton>
  )
}

export function turnInto(editor: Editor, mode: EditorMode, target: BlockId) {
  const current = currentBlock(editor)
  const all = blocks(mode)
  const block = all.find((b) => b.id === (target === current ? 'text' : target))
  if (!block?.apply) return
  let chain = editor.chain().focus()
  if (WRAPPERS.includes(current)) chain = all.find((b) => b.id === current)?.apply?.(chain) ?? chain
  block.apply(chain.setParagraph()).run()
}

export function BubbleToolbar({
  editor,
  mode,
  onLink,
  onFormula,
  extra,
  agnesRow,
  tail,
}: {
  editor: Editor
  mode: EditorMode
  onLink: () => void
  onFormula?: (seed: string) => void
  extra?: (openAgnes: () => void) => ReactNode
  agnesRow?: (back: () => void) => ReactNode
  tail?: ReactNode
}) {
  const [row, setRow] = useState<Row>('marks')
  const bar = useRef<HTMLDivElement>(null)
  const keyboard = useRef(false)
  const switchTo = (next: Row) => {
    keyboard.current = !!bar.current?.contains(document.activeElement)
    setRow(next)
  }
  useEffect(() => {
    if (!keyboard.current) return
    keyboard.current = false
    bar.current?.querySelector<HTMLElement>('button')?.focus()
  }, [row])
  useEffect(() => {
    const reset = () => setRow('marks')
    editor.on('selectionUpdate', reset)
    editor.on('blur', reset)
    return () => {
      editor.off('selectionUpdate', reset)
      editor.off('blur', reset)
    }
  }, [editor])
  const on = useEditorState({
    editor,
    selector: ({ editor: current }) => ({
      bold: current.isActive('bold'),
      italic: current.isActive('italic'),
      strike: current.isActive('strike'),
      code: current.isActive('code'),
      link: current.isActive('link'),
      block: currentBlock(current),
      oneLine:
        current.state.selection.$from.sameParent(current.state.selection.$to) &&
        current.state.selection.$from.parent.isTextblock &&
        !current.isActive('heading'),
      numberingBlocked: blocksNumbering(
        current.state.doc,
        current.state.selection.from,
        current.state.selection.to,
      ),
    }),
  })
  const choices = blocks(mode).filter((block) => block.turnInto)
  const blockLabel = choices.find((block) => block.id === on.block)?.label ?? 'Text'
  return (
    <BubbleMenu
      editor={editor}
      options={{ placement: 'top-start', shift: { padding: 8 } }}
      shouldShow={({ editor: current, element, view, state }) =>
        current.isEditable &&
        (view.hasFocus() || element.contains(document.activeElement)) &&
        !state.selection.empty &&
        !current.isActive('opaqueBlock')
      }
    >
      <div
        ref={bar}
        role="toolbar"
        aria-label="Format selection"
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 2,
          padding: 4,
          background: 'var(--ds-surface)',
          border: '1px solid var(--ds-border)',
          borderRadius: 'var(--ds-radius-md)',
          boxShadow: 'var(--ds-shadow-md)',
        }}
      >
        {row === 'agnes' && agnesRow ? (
          agnesRow(() => switchTo('marks'))
        ) : row === 'blocks' ? (
          <div
            role="group"
            aria-label="Turn into"
            className="tw:flex tw:flex-col tw:gap-0.5 tw:min-w-[200px]"
          >
            <div className="tw:flex tw:items-center tw:gap-1">
              <IconButton
                label="Back to formatting"
                variant="invisible"
                size="icon-sm"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => switchTo('marks')}
              >
                <ChevronLeftIcon aria-hidden size={16} />
              </IconButton>
              <span style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>Turn into</span>
            </div>
            {choices.map((block) => (
              <Button
                key={block.id}
                type="button"
                variant="invisible"
                size="small"
                aria-pressed={on.block === block.id}
                disabledReason={
                  block.id === 'ordered' && on.numberingBlocked && on.block !== 'ordered'
                    ? NUMBERING_BLOCKED
                    : undefined
                }
                style={{ justifyContent: 'flex-start' }}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => {
                  turnInto(editor, mode, block.id)
                  switchTo('marks')
                }}
              >
                {BLOCK_ICON[block.id]}
                <span style={{ flex: 1, textAlign: 'start' }}>{block.label}</span>
                {on.block === block.id && <CheckIcon aria-hidden size={14} />}
              </Button>
            ))}
          </div>
        ) : (
          <>
            <Button
              type="button"
              variant="invisible"
              size="small"
              aria-label={`Turn into, now ${blockLabel}`}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => switchTo('blocks')}
            >
              {blockLabel}
              <ChevronDownIcon aria-hidden size={14} />
            </Button>
            {on.block !== 'codeBlock' && (
              <>
                <Separator orientation="vertical" style={{ marginInline: 2, height: 18 }} />
                <Mark
                  label="Bold"
                  active={on.bold}
                  onClick={() => editor.chain().focus().toggleBold().run()}
                >
                  <BoldIcon aria-hidden size={16} />
                </Mark>
                <Mark
                  label="Italic"
                  active={on.italic}
                  onClick={() => editor.chain().focus().toggleItalic().run()}
                >
                  <ItalicIcon aria-hidden size={16} />
                </Mark>
                <Mark
                  label="Strikethrough"
                  active={on.strike}
                  onClick={() => editor.chain().focus().toggleStrike().run()}
                >
                  <StrikethroughIcon aria-hidden size={16} />
                </Mark>
                <Mark
                  label="Inline code"
                  active={on.code}
                  onClick={() => editor.chain().focus().toggleCode().run()}
                >
                  <Code2Icon aria-hidden size={16} />
                </Mark>
                <Mark label="Link" active={on.link} onClick={onLink}>
                  <LinkIcon aria-hidden size={16} />
                </Mark>
                {onFormula && on.oneLine && (
                  <Mark
                    label="Formula"
                    active={false}
                    onClick={() => {
                      const { from, to } = editor.state.selection
                      onFormula(editor.state.doc.textBetween(from, to, ' ').trim())
                    }}
                  >
                    <PiIcon aria-hidden size={16} />
                  </Mark>
                )}
                {extra?.(() => switchTo('agnes'))}
                {tail && (
                  <>
                    <Separator orientation="vertical" style={{ marginInline: 2, height: 18 }} />
                    {tail}
                  </>
                )}
              </>
            )}
          </>
        )}
      </div>
    </BubbleMenu>
  )
}
