import type { Editor } from '@tiptap/core'
import { useEditorState } from '@tiptap/react'
import { BubbleMenu } from '@tiptap/react/menus'
import { BoldIcon, Code2Icon, ItalicIcon, LinkIcon, StrikethroughIcon } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { IconButton } from '../../patterns'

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

export function BubbleToolbar({
  editor,
  onLink,
  extra,
}: {
  editor: Editor
  onLink: () => void
  extra?: ReactNode
}) {
  const on = useEditorState({
    editor,
    selector: ({ editor: current }) => ({
      bold: current.isActive('bold'),
      italic: current.isActive('italic'),
      strike: current.isActive('strike'),
      code: current.isActive('code'),
      link: current.isActive('link'),
    }),
  })
  return (
    <BubbleMenu
      editor={editor}
      options={{ placement: 'top' }}
      shouldShow={({ editor: current, element, view, state }) =>
        current.isEditable &&
        (view.hasFocus() || element.contains(document.activeElement)) &&
        !state.selection.empty &&
        !current.isActive('codeBlock') &&
        !current.isActive('opaqueBlock')
      }
    >
      <div
        role="toolbar"
        aria-label="Format selection"
        style={{
          display: 'flex',
          gap: 2,
          padding: 4,
          background: 'var(--ds-surface)',
          border: '1px solid var(--ds-border)',
          borderRadius: 'var(--ds-radius-md)',
          boxShadow: 'var(--ds-shadow-md)',
        }}
      >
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
        {extra}
      </div>
    </BubbleMenu>
  )
}
