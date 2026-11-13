import type { Editor } from '@tiptap/core'
import { CellSelection } from '@tiptap/pm/tables'
import { BubbleMenu, FloatingMenu } from '@tiptap/react/menus'
import { PlusIcon } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { IconButton, useNarrow } from '../../patterns'
import { TABLE_ICON } from './blockIcons'
import { TABLE_ACTIONS } from './blocks'
import { openSlash, slashMatch } from './slashMenu'

const BAR_STYLE = {
  display: 'flex',
  gap: 2,
  padding: 4,
  background: 'var(--ds-surface)',
  border: '1px solid var(--ds-border)',
  borderRadius: 'var(--ds-radius-md)',
  boxShadow: 'var(--ds-shadow-md)',
} as const

function Tool({
  label,
  disabledReason,
  onClick,
  children,
}: {
  label: string
  disabledReason?: string
  onClick: () => void
  children: ReactNode
}) {
  return (
    <IconButton
      label={label}
      variant="invisible"
      size="icon-sm"
      disabledReason={disabledReason}
      onMouseDown={(event) => event.preventDefault()}
      onClick={onClick}
    >
      {children}
    </IconButton>
  )
}

function tableBox(editor: Editor) {
  const { $from } = editor.state.selection
  for (let depth = $from.depth; depth > 0; depth--) {
    if ($from.node(depth).type.name !== 'table') continue
    const dom = editor.view.nodeDOM($from.before(depth))
    const el = dom instanceof HTMLElement ? (dom.querySelector('table') ?? dom) : null
    return el ? { getBoundingClientRect: () => el.getBoundingClientRect() } : null
  }
  return null
}

export function TableToolbar({ editor, lockedReason }: { editor: Editor; lockedReason?: string }) {
  return (
    <BubbleMenu
      editor={editor}
      pluginKey="tableToolbar"
      options={{ placement: 'top-start', offset: 6 }}
      getReferencedVirtualElement={() => tableBox(editor)}
      shouldShow={({ editor: current, element, view, state }) =>
        current.isEditable &&
        (view.hasFocus() || element.contains(document.activeElement)) &&
        (state.selection.empty || state.selection instanceof CellSelection) &&
        current.isActive('table')
      }
    >
      <div role="toolbar" aria-label="Table" style={BAR_STYLE}>
        {TABLE_ACTIONS.map((action) => (
          <Tool
            key={action.id}
            label={action.label}
            disabledReason={lockedReason}
            onClick={() => action.apply(editor.chain().focus()).run()}
          >
            {TABLE_ICON[action.id]}
          </Tool>
        ))}
      </div>
    </BubbleMenu>
  )
}

export function InsertButton({ editor, lockedReason }: { editor: Editor; lockedReason?: string }) {
  const phone = useNarrow('(max-width: 767px)')
  return (
    <FloatingMenu
      key={phone ? 'phone' : 'wide'}
      editor={editor}
      pluginKey="insertButton"
      options={{ placement: phone ? 'right' : 'left', offset: 8 }}
      shouldShow={({ editor: current, view, state }) => {
        const { $from, empty } = state.selection
        return (
          current.isEditable &&
          view.hasFocus() &&
          empty &&
          $from.parent.type.name === 'paragraph' &&
          $from.parent.content.size === 0 &&
          $from.depth === 1 &&
          !slashMatch(state)
        )
      }}
    >
      <IconButton
        label="Insert a block (type /)"
        variant="invisible"
        size="icon-sm"
        disabledReason={lockedReason}
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => openSlash(editor)}
      >
        <PlusIcon aria-hidden size={16} />
      </IconButton>
    </FloatingMenu>
  )
}
